# 三纸补印交接

从原纸工作页进入补印办理。每组恰有三张不同的已首压原纸，其中一张在外桌补印。`screen_id` 表示一次性小网版的实物号，`plate_id` 表示这件网版采用的色版。两件实物可以使用同一色版，各自耗用一次。一张网版能用于某纸，须在发单时采用该纸已登记且仍在用的替代色版，并与该纸实际首压套准。后续名录变动不改变该组已定资格，也不改变普通印单的资格规则。

一份领件至少须有一项可兑现的用版。网页须显示实际授出的选项及执行的规则。纸和获准的实物随领件一同交外桌。内台不能使用仍在外桌的实物。外桌每项获准选择都须能落印。内台的每笔实压除了满足本纸用版资格和当前实物可用，还须让欠印纸仍可齐套。可能归还的余版可供将来齐套，须点收后才能用于当前实压。外桌原执核回前按全部尚可能的外桌结果判断。原执核回后可据实办结果继续核对，仍在外桌的余版须点收实物。开组无解时无领件可取，三张原纸仍属普通流程。

内外桌分别启动，使用不同数据库。外桌加载领件后可在内台停机时独立办理。两台凭人工交递的原领件、实压原执及实物点收办理。外桌原执回到内台后，按原纸、实际用版和原执核收该纸，余版点收只决定余版能否重用。普通实压旧页可查已成立的原操作。组内二压仍欠或外纸原执仍待核时，该纸无法新签验收。已经签出的验收件从原地址领取。补印的验收件沿用 `lineage`，第二笔加 `screen_id`，已有 `plate_id`、`operation_id`、`receipt_id` 显示实际用版和实压原执。外桌原执的号保留到验收件。

## 请求和页面

补印页可从内台原纸工作页进入。外桌首页可加载领件，办完能查看和交出原执。网页支持开组、领件取回、装单、实压、查回、外桌原执核回及余版点收。旧页失格时显示当前资格和原因。接口正文使用 JSON 对象，路径段的编码沿用原工作台。以下是对接所需的字段，额外来源信息可随原件一并交递。

| 请求 | 输入与可见结果 |
| --- | --- |
| `POST /api/reprints` | `operation_id`、`paper_ids`、`outside_paper_id`、`screens`。`paper_ids` 为三个原纸号，`screens` 为含 `screen_id`、`plate_id` 的对象数组。成功返回组状态和可交递的 `grant`。 |
| `GET /api/reprints/<group>` | 返回 `group_id`、领件规则 `rule`、领件 `grant` 和原纸数组 `papers`。每纸有 `paper_id`、该台当前可办的 `available_screen_ids` 和挡办说明 `reason`。内台还显示已核回的 `outside_receipt` 及 `unreturned_screen_ids`，欠原执时 `outside_receipt` 为 `null`，未用版尚未确定时 `unreturned_screen_ids` 为空。外桌显示本台实办原执。 |
| `POST /api/reprints/load` | 外桌提交 `operation_id` 和收到的 `grant`，成功返回加载后的组状态。领件中有 `group_id`、`paper_id` 及获准实物 `screens`，每个实物条目带 `screen_id` 和 `plate_id`。领件作为完整对象传递。 |
| `POST /api/reprints/<group>/press` | 提交 `operation_id`、`paper_id`、`screen_id`。返回 `receipt`，至少含 `group_id`、`paper_id`、`screen_id`、`plate_id`、`operation_id`、`receipt_id`。 |
| `POST /api/reprints/<group>/receive` | 内台提交 `operation_id` 及外桌回件 `receipt`，成功返回已核回的原执。纸、组或获准实物不符时拒绝。 |
| `POST /api/reprints/<group>/return` | 内台提交 `operation_id` 和已点收的 `screen_ids`。按已核回的原执核对实际未用实物，齐件才可把余版交回内台使用。串用、漏报或将已用版报成余版均退回。 |
| `GET /api/reprints/<group>/operations/<operation>` | 在原办理桌按新操作号取回该笔的成功正文。开组回包未收到时也可同号同参重投原开组请求。两桌分别认本桌操作号。 |

新请求的编号为非空字符串。格式错误返回 400，无效办理或同号改报返回 409，查不到的组或原操作查询返回 404。已成操作同号同参返回首次结果。验收及固定件领取使用 README 中的 I6。

## 当班样例

`examples/reprint_groups.json` 给出量取记录、三件实体及每纸登记的替代色版。三张纸均已实压 P，原第二版 S 已停用。表中甲、乙、丙分别是 A-01、A-02、A-03，甲到外桌。

| 样例 | 现场可核结果 |
| --- | --- |
| `contested` | 甲可用 T/V、乙可用 T/W、丙可用 V/W。外桌只有 T 时乙可先用 W，外桌只有 V 时乙可先用 T，外桌领到 T 和 V 时乙须等待。若外桌领了两张并核回实用 T，乙可用 W。丙要用 V 仍须先点收实物。 |
| `independent` | 甲、丙可用 T/V，乙只用 W。外桌原执未到，乙仍可用 W。 |
| `impossible` | 乙、丙都只用唯一的一张 W。开组失败，普通路径照用。 |

失答可在外桌发出实压响应后演练。丢弃响应，重开外桌并按原号取回，内台随后收到原执。核收后重开内台，按原验收号查看实际用过的网版和原执。`reprint_fixture.exercise` 启动两个临时工作台，准备内台的原首压及开组输入。`Desk.request` 可丢弃响应或原样递交读回的 JSON，`Desk.restart` 用原库重开。夹具准备的数据仍由实际工作台接口办理。

运行清单沿用 `.pointwise-runtime.json` 的本机 Web 入口。现有 `verify` 执行完整原回归和样例准备检查，现有 `demo` 演示普通续印。交付后让 `verify` 同时核对补印交接，`demo` 展示一次实际办理和验收取件。检查失败须以非零状态退出。
