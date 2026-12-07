# -*- coding: utf-8 -*-
"""2.3 Studio 主闭环 E2E 的唯一入口（手动执行，勿被 unittest discover 收集）。

断言全部复用 ``e2e_2_3.py`` 里的同一套实现，这里只做薄封装，不复制逻辑、
不定义任何 ``unittest.TestCase``，import 本文件不会启动浏览器或后端。

用法::

    python tests/e2e/test_studio_loop.py            # 主闭环 + 跨账号隔离
    python tests/e2e/e2e_2_3.py --isolation       # 只跑跨账号隔离段
"""
import sys
import pathlib

sys.path.insert(0, str(pathlib.Path(__file__).parent))

from e2e_2_3 import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
