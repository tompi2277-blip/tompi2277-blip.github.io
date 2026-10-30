"""
performance_monitor.py
負責 Token 生成速度監控與模型自動重新載入邏輯
"""
import asyncio
import time
import subprocess
from collections import deque
from logger import log
from config import LM_STUDIO_URL, TOKEN_CHARS_PER_TOKEN, LOG_TOKEN_MONITOR_TRANSITIONS

try:
    import httpx
except ImportError:
    import requests as httpx

# 依任務類型的動態門檻（P1）
MISSION_STALE_TIMEOUTS = {
    "general":  15.0,
    "news":     15.0,
    "research": 30.0,
    "analysis": 45.0,
    "log_scan": 15.0,
}
MISSION_SPEED_THRESHOLDS = {
    "general":  3.0,
    "news":     3.0,
    "research": 2.0,
    "analysis": 1.5,
    "log_scan": 3.0,
}

class TokenSpeedMonitor:
    """Token 生成速度監控器 - 低於 3 t/s 或模型卡死自動重新載入"""
    
    def __init__(self):
        self.char_per_token = TOKEN_CHARS_PER_TOKEN
        self.token_timestamps = deque(maxlen=100)
        self.token_count = 0
        self.current_speed = 0.0
        self.last_token_time = 0.0
        self.is_generating = False
        self.is_paused = False
        self.is_vision_mode = False
        self.current_model_name = "local-model"
        self.last_reload_time = 0
        self.reload_cooldown = 120
        self.slow_count = 0
        self.slow_threshold = 2
        self.speed_threshold = 3.0
        self.check_interval = 10
        self.auto_reload_enabled = True
        self.stale_timeout = 15.0
        self.vision_stale_timeout = 90.0
        self.needs_continue_prompt = False
        self.is_reloading = False
        self.is_monitoring = False
        self.monitor_task = None
        self.on_reload_callback = None
        self.mission_type = "general"
        self._base_stale_timeout = 15.0
        self._base_speed_threshold = 3.0
    
    def consume_continue_prompt(self) -> bool:
        if self.needs_continue_prompt:
            self.needs_continue_prompt = False
            return True
        return False

    def set_paused(self, paused: bool):
        if self.is_paused != paused:
            self.is_paused = paused
            if LOG_TOKEN_MONITOR_TRANSITIONS:
                log.debug(f"{'⏸️' if paused else '▶️'} Token 監控器已{'暫停' if paused else '恢復'}")
            if not paused:
                self.last_token_time = time.time()
                self.token_timestamps.clear()

    def set_vision_mode(self, enabled: bool):
        if self.is_vision_mode != enabled:
            self.is_vision_mode = enabled
            log.debug(f"{'📡' if enabled else '📝'} 視覺模式已{'開啟' if enabled else '關閉'}")
    
    def record_token(self, char_count: int = 1):
        now = time.time()
        self.last_token_time = now
        self.is_generating = True
        t_count = char_count / self.char_per_token
        self.token_timestamps.append((now, t_count))
        self.token_count += t_count
        self._calculate_speed()
    
    def _calculate_speed(self):
        if len(self.token_timestamps) < 2: return
        data = list(self.token_timestamps)
        time_diff = data[-1][0] - data[0][0]
        if time_diff > 0:
            total_tokens = sum(item[1] for item in data)
            self.current_speed = total_tokens / time_diff
        else:
            self.current_speed = 0.0
            
    def set_generating(self, state: bool):
        self.is_generating = state
        if state:
            self.last_token_time = time.time()
        else:
            self.current_speed = 0.0
            self.token_timestamps.clear()
            self.token_count = 0

    def is_slow(self) -> bool:
        if not self.auto_reload_enabled or self.is_paused: return False
        now = time.time()
        if self.is_generating and self.last_token_time > 0:
            timeout = self.vision_stale_timeout if self.is_vision_mode else self.stale_timeout
            if now - self.last_token_time > timeout:
                log.warning(f"🚨 模型停滯偵測：已過 {now - self.last_token_time:.1f} 秒未輸出")
                self.current_speed = 0.0
                return True
        if self.is_generating and self.current_speed > 0:
            if self.current_speed < self.speed_threshold: return True
        return False
    
    async def update_current_model(self):
        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(f"{LM_STUDIO_URL}/v1/models", timeout=5.0)
                if response.status_code == 200:
                    models = response.json().get("data", [])
                    if models:
                        self.current_model_name = models[0].get("id", "local-model")
        except Exception as e: log.debug(f"取得模型名稱失敗：{e}")
    
    async def wait_for_model_ready(self, timeout: float = 120.0, poll_interval: float = 5.0) -> bool:
        start = time.time()
        async with httpx.AsyncClient() as client:
            while time.time() < (start + timeout):
                try:
                    resp = await client.get(f"{LM_STUDIO_URL}/v1/models", timeout=5.0)
                    if resp.status_code == 200:
                        loaded_ids = [m.get("id", "") for m in resp.json().get("data", [])]
                        if any(self.current_model_name in mid or mid in self.current_model_name for mid in loaded_ids):
                            log.info(f"✅ 模型已就緒 (費時 {time.time() - start:.1f}s)")
                            return True
                except Exception as e:
                    log.debug(f"[Perf] 等待模型載入 poll 失敗: {e}")
                await asyncio.sleep(poll_interval)
        return False

    async def wait_for_model_gone(self, timeout: float = 30.0, poll_interval: float = 2.0) -> bool:
        start = time.time()
        async with httpx.AsyncClient() as client:
            while time.time() - start < timeout:
                try:
                    resp = await client.get(f"{LM_STUDIO_URL}/v1/models", timeout=3.0)
                    if resp.status_code == 200:
                        loaded_ids = [m.get("id", "") for m in resp.json().get("data", [])]
                        if not any(self.current_model_name in mid or mid in self.current_model_name for mid in loaded_ids):
                            log.info(f"✅ 確認模型已卸載")
                            return True
                except Exception as e:
                    log.debug(f"[Perf] 等待模型卸載 poll 失敗: {e}")
                await asyncio.sleep(poll_interval)
        return False

    async def reload_model(self) -> bool:
        if self.is_reloading: return False
        now = time.time()
        if now - self.last_reload_time < self.reload_cooldown: return False
        self.is_reloading = True
        self.last_reload_time = now
        self.slow_count = 0
        self.current_speed = 0.0
        self.is_generating = False
        await self.update_current_model()
        log.warning(f"🚨 效能異常，引發模型重載：{self.current_model_name}")
        success = False
        try:
            await asyncio.to_thread(subprocess.run, ["lms", "unload", self.current_model_name], timeout=30)
            await self.wait_for_model_gone(timeout=30.0)
            await asyncio.sleep(2.0)
            result = await asyncio.to_thread(subprocess.run, ["lms", "load", self.current_model_name, "-y"], timeout=120)
            if result.returncode == 0: success = True
        except Exception as e: log.warning(f"⚠️ lms CLI 異常: {e}")

        if not success:
            async with httpx.AsyncClient() as client:
                for path in [f"{LM_STUDIO_URL}/api/v0/model/unload", f"{LM_STUDIO_URL}/api/v0/models/unload"]:
                    try: await client.post(path, timeout=5.0)
                    except Exception: continue
                await asyncio.sleep(2.0)
                for path in [f"{LM_STUDIO_URL}/api/v0/model/load", f"{LM_STUDIO_URL}/api/v0/models/load"]:
                    try:
                        resp = await client.post(path, json={"model": self.current_model_name}, timeout=60.0)
                        if resp.status_code == 200:
                            success = True
                            break
                    except Exception: continue

        if not success:
            self.is_reloading = False
            return False
        model_ready = await self.wait_for_model_ready()
        self.is_reloading = False
        if model_ready:
            self.needs_continue_prompt = True
            if self.on_reload_callback: await self.on_reload_callback()
            return True
        return False
    
    async def monitor_loop(self):
        await self.update_current_model()
        while self.is_monitoring:
            await asyncio.sleep(self.check_interval)
            if self.is_reloading or self.is_paused: continue
            if self.is_slow():
                self.slow_count += 1
                if self.slow_count >= self.slow_threshold:
                    # === 降級重試策略（而非直接停用）===
                    log.warning(f"🔔 效能異常已確認 (慢速計數: {self.slow_count})，嘗試降級重試...")

                    # 降級 1：放寬速度門檻（最低 1.0 t/s）
                    if self.speed_threshold > 1.0:
                        old_threshold = self.speed_threshold
                        self.speed_threshold = max(1.0, self.speed_threshold * 0.7)
                        log.info(f"📉 速度門檻降級：{old_threshold:.1f} → {self.speed_threshold:.1f} t/s")

                    # 降級 2：延長停滯超時（最長 60s）
                    if self.stale_timeout < 60.0:
                        old_stale = self.stale_timeout
                        self.stale_timeout = min(60.0, self.stale_timeout * 1.5)
                        log.info(f"⏱️ 停滯超時延長：{old_stale:.1f}s → {self.stale_timeout:.1f}s")

                    # 降級 3：多次降級後才真正停用自動重載
                    if self.slow_count >= self.slow_threshold * 3:
                        log.warning("🔕 多次降級後仍持續異常，自動重載功能已停用。")
                        self.auto_reload_enabled = False
                        self.slow_count = 0
                    else:
                        self.slow_count = 0
            else:
                # === 漸進恢復：效能正常時，依任務類型回復對應門檻 ===
                if self.speed_threshold < self._base_speed_threshold:
                    self.speed_threshold = min(self._base_speed_threshold, self.speed_threshold * 1.1)
                    log.debug(f"📈 速度門檻恢復中：{self.speed_threshold:.1f} t/s")
                if self.stale_timeout > self._base_stale_timeout:
                    self.stale_timeout = max(self._base_stale_timeout, self.stale_timeout * 0.95)
                    log.debug(f"⏱️ 停滯超時恢復中：{self.stale_timeout:.1f}s")
                self.slow_count = 0
    
    def start_monitoring(self):
        if not self.is_monitoring:
            self.is_monitoring = True
            self.monitor_task = asyncio.create_task(self.monitor_loop())
    
    def stop_monitoring(self):
        self.is_monitoring = False
        if self.monitor_task: self.monitor_task.cancel()
    
    def get_stats(self) -> dict:
        return {
            "current_speed": round(self.current_speed, 2),
            "speed_threshold": self.speed_threshold,
            "is_slow": self.is_slow(),
            "slow_count": self.slow_count,
            "is_generating": self.is_generating,
            "last_token_sec_ago": round(time.time() - self.last_token_time, 1) if self.last_token_time > 0 else None,
            "current_model": self.current_model_name,
            "auto_reload": self.auto_reload_enabled
        }

    def set_mission_type(self, mission_type: str = "general"):
        self.mission_type = mission_type
        self._base_stale_timeout = MISSION_STALE_TIMEOUTS.get(mission_type, 15.0)
        self._base_speed_threshold = MISSION_SPEED_THRESHOLDS.get(mission_type, 3.0)
        self.stale_timeout = self._base_stale_timeout
        self.speed_threshold = self._base_speed_threshold
        self.slow_count = 0
        if LOG_TOKEN_MONITOR_TRANSITIONS:
            log.debug(f"📋 任務類型「{mission_type}」：停滯超時 {self.stale_timeout}s，速度門檻 {self.speed_threshold} t/s")

    def set_threshold(self, threshold: float): self.speed_threshold = threshold
    def set_auto_reload(self, enabled: bool): self.auto_reload_enabled = enabled

_token_monitor = None
def get_token_monitor() -> TokenSpeedMonitor:
    global _token_monitor
    if _token_monitor is None: _token_monitor = TokenSpeedMonitor()
    return _token_monitor
