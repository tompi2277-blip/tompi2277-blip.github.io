import os
import asyncio
import functools
from datetime import datetime, timedelta
from logger import log

from mission_storage import MissionStorage, compute_next_run
from mission_task_runner import MissionTaskRunner
from mcp_session_manager import SessionManager
from mcp_tool_executor import ToolExecutor
from error_types import ErrorCategory

# 任務序列化間隔（秒）：上一個任務完成/異常後，等待此秒數再執行下一個
MISSION_COOLDOWN_SECONDS = 10

# Watchdog 參數
WATCHDOG_INTERVAL_SECONDS  = 60    # watchdog 每隔幾秒巡邏一次
MISSION_TIMEOUT_SECONDS    = 600   # 任務卡死強制中斷上限（10分鐘，原20分鐘太長）
MISSION_MAX_FAILURES       = 6     # 連續失敗幾次後自動停用任務

# API Health Check 參數
API_HEALTH_CHECK_TIMEOUT    = 15   # 每次 health check 超時（秒）
API_HEALTH_CHECK_RETRIES    = 3    # 最多重試次數
API_HEALTH_CHECK_RETRY_DELAY = 10  # 重試間隔（秒）

class MissionManager:
    """自主任務調度與協調器 (Orchestrator)"""
    def __init__(self):
        self.storage = MissionStorage()
        self.session_mgr = SessionManager()
        self.tool_executor = ToolExecutor()
        self.runner = MissionTaskRunner(self.storage, self.session_mgr, self.tool_executor)
        
        self.running_tasks = {}          # {mission_id: asyncio.Task}
        self.task_start_times = {}       # {mission_id: datetime}
        self.failure_counts = {}         # {mission_id: int}
        self.scheduler_task = None
        self._sem = None                 # 全局信號量，限制同時只執行 1 個任務
        self._last_scheduler_check = None  # 上次調度器檢查時間（用於休眠偵測）
        self._scheduled = set()          # 已排入佇列的 mission_id（防止重複觸發）
        self._enqueue_lock = None        # 排程臨界區鎖（避免同一迭代內重複入列）
        self._manual_locks = {}          # {mission_id: asyncio.Lock} 手動觸發互斥鎖

    @property
    def missions(self):
        return self.storage.missions

    def get_mission(self, mission_id):
        return self.storage.get_mission(mission_id)

    def add_mission(self, topic, requirements, frequency, skills=None, template=None,
                     thinking_enabled=False, reasoning_effort="medium",
                     model_override=None, provider_override=None,
                     required_tool=None, required_tool_action=None,
                     max_steps=None, schedule_time=None):
        return self.storage.add_mission(
            topic, requirements, frequency, skills, template,
            thinking_enabled=thinking_enabled,
            reasoning_effort=reasoning_effort,
            model_override=model_override,
            provider_override=provider_override,
            required_tool=required_tool,
            required_tool_action=required_tool_action,
            max_steps=max_steps,
            schedule_time=schedule_time,
        )

    def delete_mission(self, mission_id):
        self.storage.delete_mission(mission_id)
        self._scheduled.discard(mission_id)
        if mission_id in self.running_tasks:
            self.running_tasks[mission_id].cancel()
            del self.running_tasks[mission_id]

    def update_mission(self, mission_id, updates):
        m = self.storage.update_mission(mission_id, updates)
        if updates.get("status") == "disabled":
            self._scheduled.discard(mission_id)
            if mission_id in self.running_tasks:
                self.running_tasks[mission_id].cancel()
                del self.running_tasks[mission_id]
        return m

    async def run_mission_wrapper(self, mission, model_override=None, provider_override=None):
        """包裝執行邏輯，處理狀態更新、計時與守衛"""
        mission_id = mission["id"]
        self.task_start_times[mission_id] = datetime.now()
        
        if "error_counts" not in mission:
            mission["error_counts"] = {}

        def _record_mission_error(category: ErrorCategory):
            cat_key = str(category)
            mission["error_counts"][cat_key] = mission["error_counts"].get(cat_key, 0) + 1
        
        try:
            success, report = await self.runner.run_mission(mission, model_override=model_override, provider_override=provider_override)
            
            if success:
                self.failure_counts[mission_id] = 0
                log.info(f"✅ 自主任務執行完成：{mission_id}")
            else:
                self.failure_counts[mission_id] = self.failure_counts.get(mission_id, 0) + 1
                _record_mission_error(ErrorCategory.MISSION_FAILED)
                log.warning(f"⚠️ 自主任務未成功產出報告：{mission_id} (失敗次數: {self.failure_counts[mission_id]})")
                if self.failure_counts[mission_id] >= MISSION_MAX_FAILURES:
                    mission["status"] = "disabled"
                    log.error(f"🛑 任務 [{mission_id}] 失敗次數過多，已自動停用")

        except asyncio.CancelledError:
            log.warning(f"🛑 任務 [{mission_id}] 被強制中斷（watchdog 超時或手動取消）")
            self.failure_counts[mission_id] = self.failure_counts.get(mission_id, 0) + 1
            _record_mission_error(ErrorCategory.PROVIDER_TIMEOUT)
            log.warning(f"⚠️ 任務 [{mission_id}] 因中斷計入失敗 (累計: {self.failure_counts[mission_id]})")
        except Exception as e:
            log.error(f"自主任務執行異常 [{mission_id}]: {e}")
            self.failure_counts[mission_id] = self.failure_counts.get(mission_id, 0) + 1
            _record_mission_error(ErrorCategory.UNKNOWN)
            # 🔔 例外時也要發失敗通知，避免靜默失敗讓使用者以為任務在執行
            try:
                from mission_utils import show_os_popup
                show_os_popup(
                    "【Silent_Start 任務異常】",
                    f"任務發生未預期錯誤：\n{mission['topic']}\n{str(e)[:80]}"
                )
            except Exception:
                pass
        finally:
            self.task_start_times.pop(mission_id, None)
            mission["last_run"] = datetime.now().isoformat()
            mission["next_run"] = compute_next_run(
                mission.get("frequency", 1440),
                mission.get("schedule_time"),
            )
            self.storage.save_missions()

    async def _check_api_health(self) -> bool:
        """對目前系統 provider 做一次輕量 API 呼叫，確認可用後才放行任務"""
        from providers import get_system_provider, resolve_model, PROVIDER_REGISTRY
        from llm_client import stream_mcp_response

        provider = get_system_provider()
        provider_cfg = PROVIDER_REGISTRY.get(provider, {})
        model = resolve_model(provider, provider_cfg.get("default_model", ""))
        if not model:
            log.warning("⚠️ API health check skipped: no model configured")
            return True

        for attempt in range(API_HEALTH_CHECK_RETRIES):
            try:
                messages = [{"role": "user", "content": "Hi"}]
                done = False
                gen = stream_mcp_response(
                    messages=messages, tools_schema=[],
                    model_name=model, provider=provider,
                    max_tokens=5,
                ).__aiter__()
                while True:
                    try:
                        event = await asyncio.wait_for(gen.__anext__(), timeout=API_HEALTH_CHECK_TIMEOUT)
                    except StopAsyncIteration:
                        break
                    if event.get("event_type") == "done":
                        done = True
                    if event.get("event_type") == "error":
                        raise ConnectionError(event.get("error", "unknown"))
                if done:
                    log.info(f"✅ API health check passed (provider={provider}, attempt={attempt+1})")
                    return True
            except (asyncio.TimeoutError, ConnectionError) as e:
                log.warning(f"⏳ API health check failed (attempt {attempt+1}/{API_HEALTH_CHECK_RETRIES}): {e}")
                if attempt < API_HEALTH_CHECK_RETRIES - 1:
                    await asyncio.sleep(API_HEALTH_CHECK_RETRY_DELAY)

        log.error(f"❌ API health check failed after {API_HEALTH_CHECK_RETRIES} attempts (provider={provider})")
        return False

    def _cleanup_scheduled(self, mission_id, _task=None):
        """任務完成後從 _scheduled 移除（由 task callback 呼叫）"""
        self._scheduled.discard(mission_id)
        self.running_tasks.pop(mission_id, None)
        # 釋放手動觸發鎖（如果存在的話）
        lock = self._manual_locks.pop(mission_id, None)
        if lock and lock.locked():
            try:
                lock.release()
            except RuntimeError:
                pass  # already released
        log.info(f"🧹 [Scheduler] 任務 {mission_id} 已從排程佇列中移除")

    async def _scheduler_loop_iteration(self):
        """執行一次調度迴圈迭代，若發生例外則由上層捕捉，避免整個調度器崩潰"""
        now = datetime.now()
        last_check_time = self._last_scheduler_check
        
        # 偵測系統休眠喚醒 (正常循環約 30s，若跳轉超過 120s 則視為休眠後喚醒)
        if (now - last_check_time).total_seconds() > 120:
            log.info("🛌 偵測到系統可能剛從休眠喚醒，冷卻 30 秒等待網路連通...")
            await asyncio.sleep(30)
            now = datetime.now()
            # 🩺 休眠喚醒後先做 API health check，確認 provider 可用才放行任務
            if not await self._check_api_health():
                log.warning("⚠️ API 尚未就緒，跳過本輪調度，30 秒後再試")
                self._last_scheduler_check = datetime.now()
                await asyncio.sleep(30)
                return
        
        self._last_scheduler_check = now
        
        due_missions = sorted(
            [m for m in self.missions if m["status"] == "enabled" and datetime.fromisoformat(m["next_run"]) <= now],
            key=lambda m: m["next_run"]
        )

        async with self._enqueue_lock:
            for m in due_missions:
                mid = m["id"]

                # [Fix 4] 殭屍鎖偵測：_scheduled 已標記但對應 task 已完成（callback 漏觸發）
                # → 強制清理後繼續正常調度，避免任務被永久卡住
                if mid in self._scheduled:
                    existing = self.running_tasks.get(mid)
                    if existing is None or existing.done():
                        log.warning(
                            f"⚠️ [Scheduler] 任務 {mid} 偵測到殭屍鎖（task 已結束但 _scheduled 未清理），強制清理後重新調度"
                        )
                        self._scheduled.discard(mid)
                        self.running_tasks.pop(mid, None)
                    else:
                        # 任務確實仍在執行中，此為正常跳過 → 降為 debug 訊息，不製造警告雜訊
                        log.debug(f"[Scheduler] 任務 {mid} 正在執行中，本輪跳過（正常行為）")
                        continue

                existing = self.running_tasks.get(mid)
                if existing is not None and not existing.done():
                    # 二次守衛：理論上不應到達此處，保留作為安全網
                    log.debug(f"[Scheduler] 任務 {mid} 二次守衛攔截，仍在執行中，跳過")
                    continue

                # ✅ 加入佇列前先預約，防止任何 race condition
                self._scheduled.add(mid)
                # ✅ 不再提前更新 next_run，交由 run_mission_wrapper 的 finally 區塊在任務完成後更新
                # 這樣可避免任務啟動後立即崩潰導致 next_run 被提前更新、重啟後不再重試的風險

                task = asyncio.create_task(self.run_with_semaphore(m, self._sem))
                self.running_tasks[mid] = task
                # ✅ 任務完成時自動清理 _scheduled & running_tasks（使用 partial 固定 mid 值）
                task.add_done_callback(functools.partial(self._cleanup_scheduled, mid))
                log.info(f"📅 [Scheduler] 任務 {mid} ({m['topic']}) 已加入隊列")

    async def scheduler_loop(self):
        log.info("📅 任務調度器已啟動")
        self._last_scheduler_check = datetime.now()

        # [Fix 2] 啟動時同步 _scheduled 與 running_tasks
        # App 重啟後 _scheduled 為空集合，但 running_tasks 可能仍有前一個 scheduler 實例建立的任務。
        # 預先將未完成的任務加入 _scheduled，防止新 scheduler 實例重複入列同一批任務。
        stale_synced = 0
        for mid, task in list(self.running_tasks.items()):
            if not task.done() and mid not in self._scheduled:
                self._scheduled.add(mid)
                stale_synced += 1
                log.debug(f"[Scheduler] 啟動同步：任務 {mid} 已重新標記為排程中（仍在執行）")
        if stale_synced > 0:
            log.info(f"🔄 [Scheduler] 啟動同步完成：{stale_synced} 個執行中任務已重新標記，防止重複入列")

        # 🔍 啟動時掃描錯過的任務（休眠/崩潰恢復）
        # [Fix B] 加入防抖窗口：新進程重啟後，若任務在最近 3 分鐘內已執行過（舊進程剛跑完），
        # 或 checkpoint 仍存在（舊進程還在執行中），則跳過補執行，避免跨進程重複觸發。
        import os as _os
        from config import BASE_DIR as _BASE_DIR
        _checkpoint_dir = _os.path.join(_BASE_DIR, "output", "checkpoints")
        _RECENT_RUN_WINDOW = 180  # 3 分鐘內執行過視為「剛執行」

        now = datetime.now()
        catch_up = []
        skipped_recent = []
        for m in self.missions:
            mid = m["id"]
            if m["status"] != "enabled":
                continue
            if datetime.fromisoformat(m["next_run"]) > now:
                continue
            if mid in self._scheduled:  # 排除剛才已同步的執行中任務
                continue

            # 防抖 1：checkpoint 存在 → 舊進程仍在執行中，絕對跳過
            ckpt_path = _os.path.join(_checkpoint_dir, f"{mid}_mission.json")
            if _os.path.exists(ckpt_path):
                skipped_recent.append((mid, m["topic"], "checkpoint 存在（舊進程仍在執行）"))
                continue

            # 防抖 2：last_run 距今不超過 3 分鐘 → 舊進程剛完成，跳過
            last_run_str = m.get("last_run")
            if last_run_str:
                try:
                    last_run_dt = datetime.fromisoformat(last_run_str)
                    elapsed = (now - last_run_dt).total_seconds()
                    if elapsed < _RECENT_RUN_WINDOW:
                        skipped_recent.append((mid, m["topic"], f"last_run 距今僅 {elapsed:.0f}s"))
                        continue
                except Exception:
                    pass

            catch_up.append(m)

        if skipped_recent:
            for mid, topic, reason in skipped_recent:
                log.info(f"🛡️ [Scheduler] 任務 {mid} ({topic}) 跳過補執行：{reason}")
        if catch_up:
            log.info(f"🔄 [Scheduler] 偵測到 {len(catch_up)} 個錯過的任務，將立即補執行")
            for m in catch_up:
                log.info(f"  ↳ {m['id']} ({m['topic']}) — next_run: {m['next_run']}")


        while True:
            try:
                # 🧹 自動清理過期（>1 天）的中斷點檔案
                try:
                    from checkpoint import CheckpointManager
                    pruned = CheckpointManager().prune_expired()
                    if pruned > 0:
                        log.info(f"🧹 [Scheduler] 已自動清理 {pruned} 個過期（>1 天）的中斷點檔案")
                except Exception as pe:
                    log.warning(f"⚠️ [Scheduler] 清理過期中斷點檔案失敗: {pe}")

                await self._scheduler_loop_iteration()
            except Exception as e:
                log.error(f"❌ 調度器迴圈異常 (已自動恢復): {e}")
            await asyncio.sleep(30)

    async def run_with_semaphore(self, mission, sem, model_override=None, provider_override=None):
        async with sem:
            try:
                await self.run_mission_wrapper(mission, model_override=model_override, provider_override=provider_override)
            except asyncio.CancelledError:
                raise
            finally:
                # Shield 保護冷卻期
                try:
                    await asyncio.shield(asyncio.sleep(MISSION_COOLDOWN_SECONDS))
                except Exception:
                    pass  # asyncio.shield 冷卻期被取消是預期行為，安全忽略

    async def run_now_with_semaphore(self, mission, model_override=None, provider_override=None):
        """手動觸發專用，支援模型覆寫"""
        mid = mission["id"]
        if self._enqueue_lock is None:
            self._enqueue_lock = asyncio.Lock()
        async with self._enqueue_lock:
            if mid in self._scheduled:
                log.warning(f"⚠️ [Manual] 任務 {mid} 已在排程佇列中，跳過重複觸發")
                return
            if self._sem is None:
                self._sem = asyncio.Semaphore(1)
            lock = self.get_manual_lock(mid)
            self._scheduled.add(mid)
            # ✅ 不再提前更新 next_run，交由 run_mission_wrapper 的 finally 區塊統一處理

            task = asyncio.create_task(self.run_with_semaphore(mission, self._sem, model_override=model_override, provider_override=provider_override))
            self.running_tasks[mid] = task
            task.add_done_callback(functools.partial(self._cleanup_scheduled, mid))

    def get_manual_lock(self, mission_id):
        """取得或建立指定 mission 的手動觸發互斥鎖（防止短時間多次點擊）"""
        if mission_id not in self._manual_locks:
            self._manual_locks[mission_id] = asyncio.Lock()
        return self._manual_locks[mission_id]

    def release_manual_lock(self, mission_id):
        """釋放手動觸發鎖"""
        lock = self._manual_locks.pop(mission_id, None)
        if lock and lock.locked():
            lock.release()

    def start_scheduler(self):
        if self._sem is None:
            self._sem = asyncio.Semaphore(1)
        if self._enqueue_lock is None:
            self._enqueue_lock = asyncio.Lock()
        # 若已有調度器在運行，不重複建立，防止 watchdog 競爭條件
        if self.scheduler_task is not None and not self.scheduler_task.done():
            log.warning("⚠️ 調度器已在運行，跳過重複啟動")
            return self.scheduler_task

        # [Fix 3] 重建 scheduler 前，清理已完成任務的 stale _scheduled 狀態
        # 若 task callback 因例外未觸發，_scheduled 可能殘留已結束任務的 ID，
        # 導致新 scheduler 實例永遠跳過這些任務（殭屍鎖）。
        stale_ids = [
            mid for mid in list(self._scheduled)
            if mid not in self.running_tasks or self.running_tasks[mid].done()
        ]
        for mid in stale_ids:
            self._scheduled.discard(mid)
            self.running_tasks.pop(mid, None)
        if stale_ids:
            log.info(f"🧹 [Scheduler] 重啟前清理 {len(stale_ids)} 個 stale 排程記錄: {stale_ids}")

        self.scheduler_task = asyncio.create_task(self.scheduler_loop())
        return self.scheduler_task

    async def watchdog_loop(self):
        while True:
            await asyncio.sleep(WATCHDOG_INTERVAL_SECONDS)
            if self.scheduler_task is None or self.scheduler_task.done():
                # 檢查是否為被取消（人為取消，勿重啟）而非崩潰
                if self.scheduler_task is not None:
                    try:
                        exc = self.scheduler_task.exception()
                        if isinstance(exc, asyncio.CancelledError):
                            log.warning("⚠️ [Watchdog] Scheduler 被取消，不重啟，等待系統關閉")
                            continue
                    except asyncio.InvalidStateError:
                        pass  # task not yet done (race condition)
                    except Exception as e:
                        log.error(f"❌ [Watchdog] Scheduler 例外: {e}")
                log.warning("检测到 Scheduler 停止，正在重启...")
                self.start_scheduler()

            now = datetime.now()
            for mission_id, start_time in list(self.task_start_times.items()):
                if (now - start_time).total_seconds() > MISSION_TIMEOUT_SECONDS:
                    task = self.running_tasks.get(mission_id)
                    if task:
                        log.error(f"🚨 任務 {mission_id} 卡死逾時，守衛已強制中斷")
                        task.cancel()
                    self.task_start_times.pop(mission_id, None)