"""``python -m hydrology`` 入口。

直接调用 ``hydrology.app.main()``，转发 sys.argv。
"""

from __future__ import annotations

from hydrology.app import main

if __name__ == "__main__":
    raise SystemExit(main())
