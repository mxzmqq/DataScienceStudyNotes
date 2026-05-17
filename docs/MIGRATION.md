# 重构迁移指南 (v1 → v2)

本文档把当前 ``hydrology_refactor/`` 工程从 **69 文件分层结构** 平迁到
**38 文件扁平结构**，附 git mv 脚本与 sed 重写规则。

---

## 0. 准备：分支与基线

```bash
git checkout -b refactor/v2-flatten
# 提交一次基线快照（用于退路）
git tag v1-pre-flatten
```

跑一次完整回归基线快照，确保所有现有功能可对比：

```bash
python scripts/snapshot_native.py --year 2021 --month 8 --output baselines/2021-08
```

---

## 1. 目录重组（git mv）

按职责区段批量迁移，每步独立 commit 便于 bisect。

### 1.1 core/time 合并

```bash
# 5 个时段相关文件 → 1 个
git rm src/hydrology/core/time/{base,month_range,dekad_range,week_and_date_range,formatters,flood_season}.py 2>/dev/null || true
git rm src/hydrology/core/models/time_range.py
git rm src/hydrology/core/enums/time_range_kind.py
# 新文件已在 /refactored/src/hydrology/core/time_range.py
cp /path/to/refactored/src/hydrology/core/time_range.py src/hydrology/core/time_range.py
git add src/hydrology/core/time_range.py
git commit -m "refactor(core): consolidate TimeRange* into core/time_range.py (sealed types)"
```

### 1.2 core/enums 合并

```bash
git rm src/hydrology/core/enums/{__init__,dekad,data_form,hydro_query_mode,qh_lake_result_type}.py
rmdir src/hydrology/core/enums
cp /path/to/refactored/src/hydrology/core/enums.py src/hydrology/core/enums.py
git commit -am "refactor(core): consolidate enums into core/enums.py"
```

### 1.3 core/models 合并

```bash
git rm src/hydrology/core/models/{__init__,query_request,analysis_result,forecast_result}.py
rmdir src/hydrology/core/models
cp /path/to/refactored/src/hydrology/core/models.py src/hydrology/core/models.py
git commit -am "refactor(core): consolidate DTOs into core/models.py"
```

### 1.4 core/observability 合并

```bash
git rm src/hydrology/core/observability/{__init__,trace,metrics}.py
rmdir src/hydrology/core/observability
cp /path/to/refactored/src/hydrology/core/observability.py src/hydrology/core/observability.py
git commit -am "refactor(core): consolidate observability into single module"
```

### 1.5 infra 扁平化

```bash
git rm -r src/hydrology/infra/{db,logging,observability}
cp /path/to/refactored/src/hydrology/infra/{__init__.py,db.py,repositories.py,logging.py} src/hydrology/infra/
git commit -am "refactor(infra): flatten db + repositories + logging into 3 modules"
```

### 1.6 services 扁平化

```bash
git rm -r src/hydrology/services/{query,analysis,comparison,excel,visualization}
cp /path/to/refactored/src/hydrology/services/query.py src/hydrology/services/
# analysis/comparison/excel/visualization 需要单独适配新 sealed time_range；下面 §3 详述
git commit -am "refactor(services): flatten 5 service subpackages → single .py files"
```

### 1.7 ui 扁平化

```bash
git rm -r src/hydrology/ui/{controllers,viewmodels,workers,models}
git rm -r src/hydrology/ui/widgets/time_range_form
cp /path/to/refactored/src/hydrology/ui/*.py src/hydrology/ui/
cp /path/to/refactored/src/hydrology/ui/theme/*.py src/hydrology/ui/theme/
git commit -am "refactor(ui): flatten controllers/vm/workers/models + Fluent v2 theme"
```

### 1.8 bootstrap 并入 app.py

```bash
git rm -r src/hydrology/bootstrap
cp /path/to/refactored/src/hydrology/{app.py,config.py} src/hydrology/
git rm src/hydrology/config/settings.py
rmdir src/hydrology/config
git commit -am "refactor(app): merge bootstrap/ + config/ into single files"
```

---

## 2. Import 重写（sed 批量）

提交完文件移动后，全代码库 sed 一遍：

```bash
# core/time/* → core/time_range
find src tests -name "*.py" -exec sed -i \
  -e 's|from hydrology\.core\.time\.base import|from hydrology.core.time_range import|g' \
  -e 's|from hydrology\.core\.time\.month_range import|from hydrology.core.time_range import|g' \
  -e 's|from hydrology\.core\.time\.dekad_range import|from hydrology.core.time_range import|g' \
  -e 's|from hydrology\.core\.time\.week_and_date_range import|from hydrology.core.time_range import|g' \
  -e 's|from hydrology\.core\.time\.flood_season import|from hydrology.core.time_range import|g' \
  -e 's|from hydrology\.core\.models\.time_range import TimeRangeModel|from hydrology.core.time_range import MonthRange, DekadRange|g' \
  {} +

# core/enums/*  → core/enums
find src tests -name "*.py" -exec sed -i \
  -e 's|from hydrology\.core\.enums\.dekad import|from hydrology.core.enums import|g' \
  -e 's|from hydrology\.core\.enums\.data_form import|from hydrology.core.enums import|g' \
  -e 's|from hydrology\.core\.enums\.hydro_query_mode import|from hydrology.core.enums import|g' \
  -e 's|from hydrology\.core\.enums\.qh_lake_result_type import|from hydrology.core.enums import|g' \
  {} +

# TimeRangeKind 彻底删除
find src tests -name "*.py" -exec sed -i \
  -e '/from hydrology\.core\.enums\.time_range_kind import/d' \
  -e '/TimeRangeKind\./d' \
  {} +

# core/models/* → core/models
find src tests -name "*.py" -exec sed -i \
  -e 's|from hydrology\.core\.models\.query_request import|from hydrology.core.models import|g' \
  -e 's|from hydrology\.core\.models\.analysis_result import|from hydrology.core.models import|g' \
  -e 's|from hydrology\.core\.models\.forecast_result import|from hydrology.core.models import|g' \
  {} +

# core/observability/* → core/observability
find src tests -name "*.py" -exec sed -i \
  -e 's|from hydrology\.core\.observability\.trace import|from hydrology.core.observability import|g' \
  -e 's|from hydrology\.core\.observability\.metrics import|from hydrology.core.observability import|g' \
  {} +

# infra/db/* → infra.db / infra.repositories
find src tests -name "*.py" -exec sed -i \
  -e 's|from hydrology\.infra\.db\.connection import|from hydrology.infra.db import|g' \
  -e 's|from hydrology\.infra\.db\.procedures import|from hydrology.infra.db import|g' \
  -e 's|from hydrology\.infra\.db\.repositories\.base import|from hydrology.infra.db import|g' \
  -e 's|from hydrology\.infra\.db\.repositories\.hydro_repo import HydroRepoImpl|from hydrology.infra.repositories import HydroRepository|g' \
  -e 's|HydroRepoImpl|HydroRepository|g' \
  {} +

# services/query/* → services.query
find src tests -name "*.py" -exec sed -i \
  -e 's|from hydrology\.services\.query\.service import|from hydrology.services.query import|g' \
  -e 's|from hydrology\.services\.query\.cached_service import|from hydrology.services.query import|g' \
  -e 's|from hydrology\.services\.query\.projections import|from hydrology.services.query import|g' \
  -e 's|from hydrology\.services\.query\.dispatch import|from hydrology.services.query import|g' \
  -e '/from hydrology\.services\.query\.strategies import/d' \
  {} +

# ui/controllers/* → ui.controllers
find src tests -name "*.py" -exec sed -i \
  -e 's|from hydrology\.ui\.controllers\.theme_controller import|from hydrology.ui.controllers import|g' \
  -e 's|from hydrology\.ui\.controllers\.worker_orchestrator import|from hydrology.ui.controllers import|g' \
  -e 's|from hydrology\.ui\.controllers\.export_dispatcher import|from hydrology.ui.controllers import|g' \
  {} +

# ui/viewmodels/* → ui.view_model
find src tests -name "*.py" -exec sed -i \
  -e 's|from hydrology\.ui\.viewmodels\.query_viewmodel import|from hydrology.ui.view_model import|g' \
  -e 's|from hydrology\.ui\.viewmodels\.forecast_viewmodel import|from hydrology.ui.view_model import|g' \
  {} +

# ui/workers/* → ui.workers
find src tests -name "*.py" -exec sed -i \
  -e 's|from hydrology\.ui\.workers\.base import|from hydrology.ui.workers import|g' \
  -e 's|from hydrology\.ui\.workers\.query_worker import|from hydrology.ui.workers import|g' \
  -e 's|from hydrology\.ui\.workers\.report_worker import|from hydrology.ui.workers import|g' \
  -e 's|from hydrology\.ui\.workers\.comparison_worker import|from hydrology.ui.workers import|g' \
  -e 's|from hydrology\.ui\.workers\.forecast_worker import|from hydrology.ui.workers import|g' \
  {} +

# ui/models/polars_table_model → ui.table_model
find src tests -name "*.py" -exec sed -i \
  -e 's|from hydrology\.ui\.models\.polars_table_model import|from hydrology.ui.table_model import|g' \
  {} +

# Theme: DEFAULT_THEME → DEFAULT_TOKENS（FluentTokens 实例）
find src tests -name "*.py" -exec sed -i \
  -e 's|DEFAULT_THEME|DEFAULT_TOKENS|g' \
  -e 's|theme\.palette\.|tokens.color.|g' \
  -e 's|theme\.spacing\.|tokens.spacing.|g' \
  -e 's|theme\.radius\.|tokens.radius.|g' \
  -e 's|theme\.typography\.|tokens.typography.|g' \
  {} +

# config/settings → config
find src tests -name "*.py" -exec sed -i \
  -e 's|from hydrology\.config\.settings import|from hydrology.config import|g' \
  {} +

# bootstrap/* → app
find src tests -name "*.py" -exec sed -i \
  -e 's|from hydrology\.bootstrap\.container import|from hydrology.app import|g' \
  -e 's|from hydrology\.bootstrap\.services import|from hydrology.app import|g' \
  -e 's|from hydrology\.bootstrap\.ui import|from hydrology.app import|g' \
  -e 's|from hydrology\.bootstrap\.repositories import|from hydrology.app import|g' \
  {} +
```

---

## 3. 调用方手工适配（不可自动）

### 3.1 时段 API 升级

旧：

```python
tr = TimeRangeModel.from_raw(2021, 8, 8, Dekad.UPPER, None)
if tr.is_flood_season:
    ...
```

新：

```python
tr = DekadRange.from_raw(2021, 8, 8, Dekad.UPPER)
if is_flood_season(tr):
    ...
```

### 3.2 报告期号

旧：

```python
serial = (tr.start_month - 5) * 3 + tr.start_dekad - 2  # 散在多处
```

新：

```python
serial = tr.report_serial  # 仅 DekadRange 有；其他类型空串
```

### 3.3 仓储拆分

旧：``HydroRepoImpl`` 同时提供 SP 调用 + 月度面板。

新：

```python
hydro_repo = HydroRepository(registry)                       # 只调 SP
monthly_repo = MonthlyPanelRepository(registry, ...)         # 月统计表 + TTL
forecast_service = ForecastService(data_source=monthly_repo) # 注入
```

### 3.4 Strategy 类删除

四个 ``services/query/strategies.py`` 内的 Strategy 全部删除。``QueryService``
现在直接：

```python
params = req.time_range.to_query_params           # 1 行
df = repo.fetch_hydro_data(mode, **params)
```

测试 ``tests/unit/test_strategies.py`` 改名为 ``test_query_dispatch.py``，
断言换成调用参数对照。

---

## 4. 验证

每个提交后：

```bash
ruff check src tests
mypy src
tach check
pytest -q
```

完成全部步骤后跑回归对比：

```bash
python scripts/snapshot_native.py --year 2021 --month 8 --output snapshots/v2-2021-08
python scripts/compare.py baselines/2021-08 snapshots/v2-2021-08
```

要求：
- DataFrame parquet 全相同
- DOCX SHA-256 相同（或 DocxFingerprint 语义比对全过）
- Excel 字节相同

---

## 5. 回滚

任一步失败：

```bash
git reset --hard v1-pre-flatten
```
