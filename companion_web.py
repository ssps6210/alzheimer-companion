#!/usr/bin/env python3
"""爺爺語音陪伴系統：平板 Chrome 開 http://<這台電腦的 IP>:8080

程式本體在 companion/ 底下（各模組的分工見 companion/__init__.py）。
"""
from companion.app import app, main  # noqa: F401  （uvicorn companion_web:app 也能用）

if __name__ == "__main__":
    main()
