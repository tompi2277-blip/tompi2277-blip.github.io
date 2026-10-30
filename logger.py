import sys
import os
from loguru import logger
from config import LOG_DIR, LOG_LEVEL_CONSOLE, LOG_LEVEL_FILE, LOG_ROTATION, LOG_RETENTION

# 移除預設處理器
logger.remove()

# 控制台輸出
logger.add(
    sys.stderr,
    level=LOG_LEVEL_CONSOLE,
    format="<green>{time:HH:mm:ss}</green> | <level>{level:<8}</level> | <cyan>{function}</cyan> - <level>{message}</level>",
    colorize=True
)

# 檔案輸出（輪轉日誌，避免過大）
os.makedirs(LOG_DIR, exist_ok=True)

logger.add(
    os.path.join(LOG_DIR, "agent_{time:YYYY-MM-DD}.log"),
    rotation=LOG_ROTATION,
    retention=LOG_RETENTION,
    level=LOG_LEVEL_FILE,
    encoding="utf-8",
    format="{time:YYYY-MM-DD HH:mm:ss} | {level:<8} | {function} - {message}"
)

log = logger
