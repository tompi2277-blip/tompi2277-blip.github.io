"""
gpu_monitor.py
專門負責 GPU (VRAM 與 負載) 的硬體監控
"""
import subprocess
import os
from typing import Dict, List, Optional
from logger import log

class SystemMonitor:
    """GPU 資訊與 VRAM 監控"""

    @staticmethod
    def get_gpu_info() -> List[Dict]:
        gpus = SystemMonitor._try_nvidia()
        if gpus:
            return gpus
        gpus = SystemMonitor._try_amd()
        if gpus:
            return gpus
        return SystemMonitor._try_gputil()

    @staticmethod
    def _try_nvidia() -> List[Dict]:
        try:
            result = subprocess.run(
                ["nvidia-smi",
                 "--query-gpu=index,name,memory.total,memory.used,memory.free,utilization.gpu",
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, check=True, timeout=5,
            )
            gpus = []
            for line in result.stdout.strip().split("\n"):
                if not line or "," not in line: continue
                parts = [p.strip() for p in line.split(",")]
                if len(parts) < 6: continue
                total = float(parts[2])
                used  = float(parts[3])
                gpus.append({
                    "vendor": "NVIDIA", "index": int(parts[0]), "name": parts[1],
                    "vram_total_mb": total, "vram_used_mb": used,
                    "vram_free_mb": float(parts[4]), "gpu_util_pct": float(parts[5]),
                    "vram_used_pct": round(used / total * 100, 1) if total > 0 else 0,
                })
            return gpus
        except Exception as e:
            log.debug(f"nvidia-smi 不可用: {e}")
            return []

    @staticmethod
    def _try_amd() -> List[Dict]:
        try:
            result = subprocess.run(
                ["rocm-smi", "--showmeminfo", "vram", "--json"],
                capture_output=True, text=True, timeout=5,
            )
            import json
            data = json.loads(result.stdout)
            gpus = []
            for i, (key, val) in enumerate(data.items()):
                total = float(val.get("VRAM Total Memory (B)", 0)) / (1024 ** 2)
                used  = float(val.get("VRAM Total Used Memory (B)", 0)) / (1024 ** 2)
                gpus.append({
                    "vendor": "AMD", "index": i, "name": key,
                    "vram_total_mb": total, "vram_used_mb": used,
                    "vram_free_mb": total - used, "gpu_util_pct": 0,
                    "vram_used_pct": round(used / total * 100, 1) if total > 0 else 0,
                })
            return gpus
        except Exception as e:
            log.debug(f"rocm-smi 不可用: {e}")
            return []

    @staticmethod
    def _try_gputil() -> List[Dict]:
        try:
            import GPUtil
            gpus = []
            for gpu in GPUtil.getGPUs():
                total = gpu.memoryTotal
                used  = gpu.memoryUsed
                gpus.append({
                    "vendor": "NVIDIA(GPUtil)", "index": gpu.id, "name": gpu.name,
                    "vram_total_mb": total, "vram_used_mb": used,
                    "vram_free_mb": gpu.memoryFree, "gpu_util_pct": gpu.load * 100,
                    "vram_used_pct": round(used / total * 100, 1) if total > 0 else 0,
                })
            return gpus
        except Exception as e:
            log.debug(f"GPUtil 不可用: {e}")
            return []

    @staticmethod
    def get_lm_studio_vram_mb() -> Optional[float]:
        lm_pid = SystemMonitor._find_lm_pid()
        if lm_pid is None: return None
        try:
            result = subprocess.run(
                ["nvidia-smi", "--query-compute-apps=pid,used_memory",
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=5,
            )
            for line in result.stdout.strip().split("\n"):
                if not line: continue
                parts = [p.strip() for p in line.split(",")]
                if len(parts) >= 2 and str(lm_pid) == parts[0].strip():
                    val = parts[1]
                    if val and "[N/A]" not in val:
                        return float(val)
            # per-process 查不到，fallback 用整張卡的 used memory
            result2 = subprocess.run(
                ["nvidia-smi", "--query-gpu=memory.used",
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=5,
            )
            used = result2.stdout.strip().split("\n")[0].strip()
            if used:
                return float(used)
        except Exception as e:
            log.debug(f"[GPU] 解析 lm pid vram 失敗: {e}")
        return None

    @staticmethod
    def _find_lm_pid() -> Optional[int]:
        import psutil
        NAMES = ("lm studio", "lm-studio", "lmstudio", "lms")
        for proc in psutil.process_iter(["pid", "name"]):
            try:
                if any(n in proc.info["name"].lower() for n in NAMES):
                    return proc.info["pid"]
            except (psutil.NoSuchProcess, psutil.AccessDenied): continue
        return None

    @staticmethod
    def vram_summary() -> Dict:
        gpus = SystemMonitor.get_gpu_info()
        if not gpus:
            return {"gpus": [], "lm_used_mb": None, "total_mb": 0, "used_mb": 0, "free_mb": 0, "used_pct": 0}
        total = sum(g["vram_total_mb"] for g in gpus)
        used  = sum(g["vram_used_mb"]  for g in gpus)
        free  = sum(g["vram_free_mb"]  for g in gpus)
        return {
            "gpus": gpus, "lm_used_mb": SystemMonitor.get_lm_studio_vram_mb(),
            "total_mb": round(total), "used_mb": round(used), "free_mb": round(free),
            "used_pct": round(used / total * 100, 1) if total > 0 else 0,
        }
