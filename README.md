# 河湾社区丝印工作台

工作台服务于河湾社区丝印工坊的双版纸卡校样。师傅量取色版标点，排样员校核次序并发原纸印单，助教在网页办理实压和续印，验样员按实际记录签存并提供验收号。印台以 SQLite 提交模拟纸面落印。运行需要 Python 3.11 标准库。

```sh
python3 -B -m desk.server seed --db workbench.sqlite3
python3 -B -m desk.server serve --db workbench.sqlite3
python3 -B check_project.py
python3 -B -m desk.server demo
```

打开 `http://127.0.0.1:8000/` 领取原纸单。`serve` 创建或重开指定数据库。`seed` 显式导入当班样例，版、核定、印单和导入标记共同提交。重复导入保留已登记的停版、实压及验收状态。首次导入与已有纸号或版号冲突时整批回滚。`demo` 在隔离的临时库和本机 HTTP 服务上提交实压、丢弃首笔响应、停版、查回、另选替代版并验收。

## 当班办理

1. 师傅登记色版号、图案、原点和带名称的局部标点。
2. 排样员提交有序两版核定，取得核定号。
3. 凭核定号和相同次序为原纸发单。助教从队列打开原纸工作页。
4. 点击要使用的版对应的实压单链接。办理页地址包含这次操作的原号、序次及版号。点击实压按钮完成一次提交。
5. 响应丢失时，按原办理页地址重新打开，或使用原页的查回动作。待查页保留操作号并提供查回按钮。原操作明确未成立时，按页面显示的纸面进度办理。
6. 师傅停用原第二版并给指定原纸登记替代候选。候选登记保留原计划，实压资格由该纸的实压及正式用版决定。
7. 助教在工作页明确选取第二版。若旧选择已停用，提交会显示拒绝和当前选项。另选须打开对应的新办理页并提交。
8. 双版齐套后点击核收。验样员以实压留下的基准与顺序签存。
9. 按验收号领取固定件，核对原纸及两笔实用版和原执。

P 的纸面原点为 (10,20)，局部 u=(1,2)、v=(4,2)。S 的原点为 (8,20)，局部 u=(3,2)、v=(6,2)。逐轴整数相加，两版均得到 u=(11,22)、v=(14,22)。T 在该基准上相容。Q 与 P 同图，Q 的基准为 u=(12,22)、v=(15,22)，与 U 相容。`A-01` 的原计划为 P/S，`B-01` 为 Q/U。两张纸即使都登记 T，也只有实压 P 的纸能用 T 续印。标点名集合与每个名称的完整纸面坐标都须一致。空集、重名、缺轴或非整数拒绝，标点输入顺序可以不同。

## HTTP 接口

表中 API 正文使用 `application/json`。色版号、原纸号和操作号使用非空字符串，URL 路径段应按 UTF-8 百分号编码，编号 `.` 和 `..` 保留。浏览器压印和查回表单使用 `application/x-www-form-urlencoded`。

| 契约 | 请求 | 正文或结果 |
| --- | --- | --- |
| I1 | `POST /api/plates` | `plate_id`、`pattern`、`origin` 为 `[x,y]`、`marks` 为包含 `name,x,y` 的对象数组。返回原量取记录、纸面基准和正式状态。 |
| I1 | `GET /api/plates/<plate>` | 读取具名色版与出处。 |
| I1 | `POST /api/pairs` | `first_plate,second_plate`。返回有序 `approval_id` 和基准。 |
| I1 | `POST /api/plates/<plate>/retire` | 空对象 `{}`。停用该版，重复停用维持已停状态。 |
| I2 | `POST /api/jobs` | `paper_id,approval_id,first_plate,second_plate`。发单时核对核定次序和可用状态。 |
| I2 | `POST /api/papers/<paper>/substitutes` | `plate_id`。登记该纸的替代第二版，允许重复登记同一候选。 |
| I3 | `GET /`、`GET /papers/<paper>` | 队列和原纸工作页。确切办理页还带 `operation_id,sequence,plate_id` 查询字段。 |
| I3 | `POST /papers/<paper>` | `action` 为 `press` 或 `lookup`，另有 `paper_id,operation_id,sequence,plate_id`。有办理链接时表单须与链接的上下文一致。 |
| I4 | `POST /api/imprints` | `paper_id,operation_id,sequence,plate_id`。序次为整数 1 或 2。成功返回确切实压、实用版、基准及 `receipt_id`。 |
| I5 | `GET /api/papers/<paper>/operations/<operation>` | 返回 `committed`、`pending` 或 `not_committed` 及已成立时的 `receipt`。 |
| I5 | `GET /api/papers/<paper>/imprints` | 按实压序次读取原纸事实。 |
| I6 | `POST /papers/<paper>/inspect`、`POST /api/papers/<paper>/inspect` | 签存验收件。先前已签时返回同一件。 |
| I6 | `GET /acceptances/<number>`、`GET /api/acceptances/<number>` | 读取固定件，包含 `acceptance_id,paper_id,lineage`。每笔出处包括序次、版号、操作号及原执。 |
| R1 | `POST /api/reprints` | 三纸补印开组：`operation_id,paper_ids,outside_paper_id,screens`。冻结各纸替代资格与首压套准，排不齐返回 409，三纸照普通流程。成功返回组状态与可交外桌的 `grant`。 |
| R1 | `GET /api/reprints/<group>` | 内台返回 `group_id,rule,grant,papers,outside_receipt,unreturned_screen_ids`；外桌返回装单组状态与本台原执。 |
| R2 | `POST /api/reprints/load` | 外桌以独立库装入完整 `grant` 领件，断联后仍可办理。 |
| R3 | `POST /api/reprints/<group>/press` | 内台或外桌实压：`operation_id,paper_id,screen_id`。外桌任一获准实物可落印一次；内台实压须保住外桌每种尚可能结果下的齐套资格。 |
| R4 | `POST /api/reprints/<group>/receive` | 内台核回外桌原执 `receipt`，按原纸、实际用版和原执落库第二笔实压。 |
| R4 | `POST /api/reprints/<group>/return` | 内台点收余版实物 `screen_ids`，齐件后未用版才可重用；串用、漏报、以已用版充余版返回 409。 |
| R5 | `GET /api/reprints/<group>/operations/<operation>` | 按本桌操作号查回 `committed/pending/not_committed`；两桌分别认本桌操作号。 |

I4 每笔首次受理在 SQLite 写事务中核实同纸进度和正式用版。停用使用相同的写入顺序。停用先完成时旧版无法首次落印，落印先完成时可凭原号同参复领。相同操作号在办理中或已有原执时改参会被拒绝。实压记录和原执原子提交。工作台按一份数据库运行一个服务实例，实例记录尚在受理中的操作，已落盘事实供重开查回。

`200` 表示读取、复领或实压成功，`201` 表示登记、发单或验收签存，`202` 表示仍待查。`400` 表示输入格式有误，`404` 表示所查实体不存在，`409` 表示业务条件不满足或原号归属冲突。失效的实压表单返回本纸工作页。存储失败后可按原号查回确定结果。欠印或不相容的纸没有新验收件，齐套后可再次办理。

完整回归使用真实本机 HTTP、临时数据库和实际表单。`tests/test_proof_flow.py` 检查计算、发单、冲突和重复初始化。`tests/test_press_flow.py` 检查双版次序、失答前后、并行待查、原号冲突、停版先后及实际套准。`tests/test_inspection_flow.py` 检查欠印复验、逆字典序实用版出处和固定件重开领取。`tests/test_reprint_flow.py` 检查三纸补印开组、外桌独立装单与断联查回、安全实压、原执核回、余版点收、固定件 `screen_id` 及 400/404/409 边界。`reprint_fixture.py verify` 先跑完整原回归，再演练三个补印样例并演示一次完整交接与验收。
