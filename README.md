# 巡展空箱缓冲填料预配

溏石巡回展四人空箱运输交接台的纯后端工作流。来自各地展点的可复用空箱先过模拟装载台，用等重配块做压缩和空余量记录。过去按箱型领统一厚度，一些薄垫回站重领，临界箱直接下发又缺少试垫依据。向空箱装配台交接三档厚度建议和级别概率，按提箱倒计时分派整箱试垫与领料。

## 本机启动

```bash
cp .env.example .env
python3 -c 'import pathlib,secrets; p=pathlib.Path(".env"); s=p.read_text(); p.write_text(s.replace("replace-with-a-random-string-of-32-or-more-characters",secrets.token_hex(32))); p.chmod(0o600)'
docker compose up -d --build --wait
curl --fail http://127.0.0.1:18328/healthz
curl --fail http://127.0.0.1:18328/api/workflow
```

直接访问 API 使用端口 19328，通过网关使用 18328，PostgreSQL 映射至 17828。所有对外端口绑定到回环地址。`/openapi.json` 提供请求与响应结构。Redis、PostgreSQL、API、后台作业和 Nginx 网关各自带健康检查。

首次启动会按 `SEED_DEMO=true` 准备 `tangshi-empty-crate-calibration-C42.csv` 的合成观测及三种角色。可在容器里执行 `docker compose exec -T backend python -m scripts.seed_demo` 重跑装载。密码 `Local-museum-2026!` 仅供本地演示。非演示部署应设置独立的 `JWT_SECRET` 和 `POSTGRES_PASSWORD`，禁用 `SEED_DEMO`，并按部署环境配置 TLS。手工清理使用 `docker compose down`。只有明确要清除本地数据时才加 `-v`。

| 用户 | 角色权限 |
|---|---|
| analyst | 导入观测、提交计算、浏览并下载已发布产物 |
| reviewer | 审核门槛、记录最终结论、读取审计、下载已发布产物 |
| reader | 查看观测、运行摘要和已发布产物 |

## 按班次交接

1. 分析员在 08:30 从 `POST /api/auth/login` 获得令牌。
2. 值班员通过 `GET /api/touring-empty-crate-tests` 定位 `tangshi-empty-crate-calibration-C42.csv`。自有批次通过 `POST /api/touring-empty-crate-tests` 以名称和 JSON 行导入。
3. 通过 `POST /api/runs` 提交 `dataset_id` 及可选 `parameters`。重复请求复用 `Idempotency-Key`。
4. 运行从 `queued` 进入 `running`，最终保存 `succeeded` 或 `failed`。使用 `GET /api/runs/{id}` 获取结果。该结果的 `handoff.review_ids` 列出待复核项。
5. 审核员检查 比例优势有序 Logistic 分类 指标 `holdout_crate_ranked_probability_score`。门槛为 ≤ 0.19，低质量输出只能拒绝。
6. 审核员向 `PUT /api/runs/{id}/review` 写入 `approve` 或 `reject` 及说明。
7. 下游从 `GET /api/runs/{id}/release` 取带输入 SHA-256 的发布清单，并从同前缀的 `release.csv` 获取观测级或特征级交付。

登录请求样例

```bash
curl --fail http://127.0.0.1:18328/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"analyst","password":"Local-museum-2026!"}'
```

后续请求需提供 `Authorization: Bearer <access_token>`。读接口使用 `limit`、`offset` 分页。数据名称在同一工程内唯一，重复上传相同内容返回同一批次 ID。

## 容量约束交接

审批通过后，`GET /api/runs/{id}/release/crate-padding-trials?capacity=5` 生成本班次计划。
容量接受 0–500 的整数。容量为 0 时交接项为空，同时保留本批的需求摘要。下游可用返回的输入 SHA-256 定位源批次。

### 巡展空箱填料预配

巡回展交接员以等重试块测试空箱，按 `tangshi-empty-crate-calibration-C42.csv` 录入空隙、试块压缩、振动位移和加载重量。验证档位是薄 12 mm、标准 20 mm、厚 32 mm 三档。已测记录至少每档八条，候排档位填零。所有资源和实绩均为模拟，输出用于空箱试垫准备。

比例优势 Logistic 用同一组系数和严格递增的两条累计分隔点拟合三档，档位概率来自两条累计曲线之差。固定分层留出，按两道累计阈值的平方概率误差均值评分，同时比较既有档位频率基线。最高概率达不到验收设定或读数超出拟合支持时，放到试块复查。

审核后 `capacity` 代表装配台可处理的整箱工位数，按最早提箱、较大预期档位、箱号排序。按空箱交接点与厚度分别汇总填料套数，单列待试块和超出现班容量的箱号。容量 0 仅返回待办，实物装配仍由交接员复验。

## 观测与算法

每行均需提供批次内唯一的 `id`。范围、参数默认值和错误由 `/api/workflow` 与 API 共同约束。

| 字段 | 输入范围 |
|---|---|
| `depot` | 类别字符串 |
| `foam_channel` | 类别字符串 |
| `gap_mm` | 0–110 |
| `deflection_mm` | 0–24 |
| `vibration_mm` | 0–15 |
| `fixture_load_kg` | 0–140 |
| `pickup_hours` | 0–96 |
| `observed` | 0–1 |
| `validated_tier` | 0–3 |

调优字段为 `confidence_floor`。可查阅 `backend/src/domain/algorithm.py` 中的拟合、指标和导出字段。`fixture.py` 固定模拟数据随机种子，作业保存输入哈希及算法参数。演示数据用于验证代码和交接流程，门槛为该模拟团队的验收设置。

## 源码

- `backend/src/domain/` 定义观测、算法、复核门槛和样本。
- `backend/src/routes/`、`schemas/`、`services/`、`models/` 分别处理 HTTP、数据结构、业务和查询。
- `backend/src/worker.py` 执行后台任务。PostgreSQL 保存队列和领取租约，Redis 加速唤醒并执行请求配额。
- `backend/migrations/` 保存数据库约束。角色、作业状态及审核枚举同时见 `backend/src/enums.py`。

本地开发使用 Python 3.11.2，容器构建时验证补丁版本。安装 `backend/requirements.txt` 并设置 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET` 后，在 `backend/` 执行 `uvicorn src.app:app` 及 `python -m src.worker`。也可以直接通过 Compose 验证完整工作流。

License: MIT
