"""兼容旧入口：等价于 python start.py（一键启动）"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from start import main

if __name__ == "__main__":
    main()