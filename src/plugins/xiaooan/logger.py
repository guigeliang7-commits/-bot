"""小安日志系统"""

import logging
from logging.handlers import RotatingFileHandler

def setup_logger():
    logger = logging.getLogger("xiaooan")
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    logger.propagate = False

    fh = RotatingFileHandler(
        "xiaooan.log", maxBytes=10 * 1024 * 1024,
        backupCount=5, encoding="utf-8"
    )
    fmt = logging.Formatter('%(asctime)s [%(levelname)s] %(message)s')
    fh.setFormatter(fmt)

    ch = logging.StreamHandler()
    ch.setFormatter(fmt)

    logger.addHandler(fh)
    logger.addHandler(ch)
    return logger

log = setup_logger()