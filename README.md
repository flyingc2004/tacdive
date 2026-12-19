# TacDive · CaP-X 机械臂控制台

同一个浏览器窗口可切换七个 Isaac Sim 任务。仿真、统一动作服务和录像在 Linux 服务器运行，Mac 只需浏览器和 SSH。程序本身不连接模型或 Skydive，不读取账号凭据。

![TacDive 控制台，展示双相机、指尖触觉图、特征值和机械臂操作面板](docs/tactile-features.png)

[查看移动面板](docs/move.png) · [查看位姿面板](docs/pose.png) · [查看夹爪面板](docs/gripper.png)

默认允许按需查询仿真几何。第一次成功查询后，页眉显示 **Geometry assisted**，该局的 `result.json` 记录 `geometry_used: true`。启动命令加 `--vision-only` 会关闭物体和抓取位姿查询，数值控制仍可用。触觉显示由 `--tactile` 单独控制，默认关闭。做纯视觉对照时使用 `--vision-only --tactile off`。控制台始终隐藏重量标签和判分细节。

## 任务和种子

在服务器项目目录执行以下命令，后台等待空卡；已有会话时只需执行第二行：

```sh
tmux new-session -d -s tacdive './scripts/start.sh --gpu auto --idle-only --port 8126 --web 8766 --task weight_classify --seed 44015 --tactile features'
./scripts/status.sh
```

Mac 运行 `ssh -N -L 127.0.0.1:8766:127.0.0.1:8766 SERVER`，就绪后打开状态命令给出的私有链接。网页顶部选 **Task / Seed / Tactile**，按 **Load** 并确认。只有 READY 或 FINISHED 才能切换。右侧任务说明对应当前已加载的回合。**Reset** 始终重置当前种子，不读取尚未提交的输入框。

| Task / 启动参数 | 目标 | 可查询的公开对象 |
| --- | --- | --- |
| Weight / `weight_classify` | 轻放蓝盘，重放黄盘，直立放置 | `block`、`blue_plate`、`yellow_plate` |
| Roughness / `grasp_classify` | 粗糙放橙垫，光滑放绿垫 | `prism`、`orange_pad`、`green_pad` |
| Hardness / `hardness_classify` | 软放蓝盘，硬放黄盘，直立放置 | `block`、`blue_plate`、`yellow_plate` |
| Combination / `tactile_memory_match` | 将匹配的候选放到目标垫 | `reference_object`、`candidate_left`、`candidate_right`、`match_slot` |
| Strap / `tension_strap` | 按页眉的目标力、保持时间与容差执行，最后提交 | `free_handle`（别名 `elastic_strap`） |
| Bulb / `bulb_tightening` | 旋紧灯泡 | `light_bulb` |
| Blind box / `blind_pick_balls` | 将纹理球放进碗中 | 禁用物体查询、视图和选点。仅显示公开容器尺寸与位置、机器人状态及所选触觉信息 |

前三个分类任务只换种子时使用原生 reset。其他任务换种子、跨任务或切换触觉模式时，先封存旧局，再串行重启仿真和网页，原端口、链接和隧道保持不变。页面自动重连，期间不重放动作。未提交的旧局记为中断（`reason=switched` 或 `reset`，`completed=null`）。若启动失败，检查会话日志，修复后重新启动。重开整个会话时需获取新链接。

## 运行环境

本仓库包含控制台、仿真适配器、回放和测试。运行仿真需要在 Linux 服务器上配置好 CaP-X、Isaac Sim、OpenTacBench 和任务资产。外部依赖、实验日志和录像都不随仓库分发。

启动脚本在 `/mnt/data/$(id -un)/opentacbench` 查找依赖。若安装在其他位置，先将 `OPENTAC_HOME` 设为实际根目录。该目录下应有 `cap-tac-skillopt`、`OpenTacBench-cross-seed-trace`、`UniVTAC-composable-tactile-slots`、`conda-envs/UniVTAC`、`logger2skill-server-http` 和 `cap-agent0-baselines/client-env`。

仓库已包含编译后的前端。首次克隆后在项目目录运行 `./scripts/setup-browser.sh` 安装录像回放所用的 Chromium 和 Playwright，需要 Node、npm 和下载网络。

依赖不在上述目录布局时，可参照 `.env.example` 在本项目的 `.env` 分别设置网页 Python、仿真环境、CaP-X、OpenTacBench、TacEx 和服务依赖路径。启动、停止、状态及录像导出脚本会统一读取该文件；`.env` 不进入 Git。无需复制或修改其他仓库。

## 触觉对照实验

| 组别 | 启动参数 | Skydive 可见的触觉信息 |
| --- | --- | --- |
| [A 组界面](docs/tactile-raw.png) | `--tactile raw` | 左右 GelSight 原始标记图和每指最小深度，单位 mm |
| [B 组界面](docs/tactile-features.png) | `--tactile features` | A 组全部输入，再加每指的接触标志、标记位移、方向一致性、剪切 X 和 Y、各向异性 |

可在网页用 **Load** 切换组别，也可以分别启动。**Reset** 保留组别。以下示例和离线配对脚本针对重量分类。

```sh
# A 组
./scripts/start.sh --gpu auto --seed 44014 --tactile raw

# B 组
./scripts/start.sh --gpu auto --seed 44014 --tactile features
```

让两组使用相同的模型版本、[Skydive 实验提示词](docs/skydive-weight-classify.txt)、几何查询权限和动作预算。每局开新的 Skydive 会话，轮换 A/B 顺序，使用相同的种子列表。提示词使用默认开启的几何查询，要求先用 28.5 mm 自适应闭爪，再沿 Z+ 分三次各试提 10 mm。界面仍允许手动选择其他数值。

**读数口径**

- 两组在同一次渲染中读取相机与触觉缓存，同一包内共用 `frame.seq` 和 `frame.step`。动作进行中和动作结束时推送最新样本，静止时保持最后一帧。采样不主动刷新传感器，不增加物理步。保留原生夹爪控制和运动规划，未启用其他分支的 `--observation-mode raw`。同一种子复跑仍可能出现物理轨迹和帧数差异。
- 触觉图来自 `rgb_marker`，使用原分辨率无损 PNG。深度为指尖传感器深度图的最小值，按毫米保留三位小数。它与夹爪开度、相机深度各自独立。初始数据缺失会阻止启动，动作中缺失的数值显示为横线，缺失图像不会沿用上一帧。
- B 组沿用 CaP-X 的公开字段。接触标志仅表示表面进入传感器量程，无法单独证明夹稳。位移、剪切和一致性使用传感器内部的亚像素标记坐标，精度可能超过浏览器中可辨别的图像变化。位移是标记坐标变化两分量绝对值的平均值。剪切保留传感器图像轴方向和符号，参考位置随任务重置，左右指安装方向可能镜像。一致性是平均向量的模与各向量模均值之比。各向异性取灰度图行间与列间平均绝对差的比值。两组都不提供重量预测、滑动提示、剪切箭头或动作建议。

**记录与配对**

`config.json`、`result.json`、`GET /api/v1/capabilities` 和 `GET /api/v1/state` 标明 `tactile_mode`。启用触觉后，`states.jsonl` 中的 `frame.tactile.left` 和 `right` 保存该组允许的读数。`.frames/<seq>-left.png` 与 `.frames/<seq>-right.png` 保存双指原图，GUI 回放按当时组别显示。A 组的网页、公开状态与回放都没有派生特征值。

```sh
python3 scripts/compare_tactile.py
```

默认扫描 `runs/`。只配对同一种子、同一配置且已正常提交并获得原生判分的两局，汇总任务成功率、从首次动作到提交的耗时中位数、整局实际时间和仿真时间。检查输出中的 `excluded`，重置、中断和缺少另一组的回合须单独报告。同一组别和种子有多局时，可把要比较的回合目录作为位置参数传入。

默认要求两局的物理卡号一致。自动选卡可能让 A、B 分别跑在不同的卡上。需要跨卡复核时用 `python3 scripts/compare_tactile.py --allow-cross-gpu`，其他配置仍须匹配。逐对检查 `same_gpu` 和两组的 `gpu`。不同卡上的并发负载可能影响耗时，不能把耗时差异直接归因于触觉显示方式。

抓取和轻重判断分别复核。建议以试提时物块随夹爪离桌为抓取成功，以搬运前选定的目标托盘与真实重量是否匹配为判断正确。看不出选择时留空。可在实验完成后用 `--reviews reviews.json` 单独载入人工复核结果，每个指标只统计两组均有复核值的配对，缺失记为 `null`。复核文件不传入控制台。

```json
{
  "example-episode-a": {"grasped": true, "classification_correct": false},
  "example-episode-b": {"grasped": true, "classification_correct": true}
}
```

## 在 Mac 上打开

把下面的 `SERVER` 换成平常用的 SSH 别名或 `用户名@主机名`，将 `~/tacdive` 换成服务器上的项目目录，在 Mac 终端执行。

```sh
ssh -tt -o ExitOnForwardFailure=yes -L 127.0.0.1:8765:127.0.0.1:8765 SERVER \
  'cd ~/tacdive && ./scripts/start.sh --gpu auto'
```

等到终端显示所选 GPU 校验通过和 `Private link`，用同一台 Mac 的浏览器打开该行完整地址，保留 `#` 后面的会话密钥。保持终端连接。页面读入密钥后会隐藏 URL 片段。每次启动都会生成新密钥，一次只允许一个浏览器页面操控。无需从服务器反向连接 Mac。

已有服务时，在服务器项目目录运行 `./scripts/status.sh` 查看本次会话地址，Mac 单独运行 `ssh -N -L 127.0.0.1:8765:127.0.0.1:8765 SERVER` 即可。只转发网页端口。仿真端口 8120 和网页端口 8765 均绑定服务器本机，勿公开链接、转发仿真端口或共享密钥。

- 默认 `--gpu auto` 每 5 秒一次性查询物理卡 0–7，各卡独立计时。第一张连续 60 秒有至少 11 GiB 空闲显存的卡会启动一个实例。若多卡同时达标，选当下空闲显存最多的一张，显存相同取卡号较小者。等待期间不占显存，用 `./scripts/status.sh` 查看各卡余量，按 Ctrl+C 或用 `./scripts/stop.sh` 取消。
- 共享服务器建议加 `--idle-only`，同时要求无计算进程、显存已用不超过 512 MiB、利用率不超过 5%。未取得读数或有进程时重新计时。每次重建 Isaac 进程都重新选卡，不迁移正在执行的回合。
- 自动模式下，若 Isaac Sim 在启动阶段因显存不足退出，会保留失败日志并重新选卡。仿真就绪后不再选卡，也不会自动重开已开始的实验。
- 固定卡号可用 `./scripts/start.sh --gpu 4 --wait-gpu`，支持 0–7。固定卡时加 `--wait-gpu` 默认等待连续 10 秒达到显存门槛，省略时直接启动。两种等待模式均支持 `--gpu-stable-seconds` 设置 10、30、60 或 120 秒。种子默认 44014。端口被占用时可指定 `--port` 和 `--web`，修改网页端口后相应调整 SSH 转发。
- 每次只用选定的卡。启动时校验 CUDA 进程 UUID 和 Kit 的渲染设备，端口冲突时退出，不会接管其他实验。网页、录像和每局配置都会记录所选卡号。
- 点 **Finish task** 并确认，等状态变为 **FINISHED**。随后可以按 Ctrl+C 或另开服务器终端运行 `./scripts/stop.sh` 释放 GPU。只关闭网页不会关闭仿真。导出视频的进程可以在后台继续运行。
- 启动日志在终端显示的 `/tmp/capx-vision.*/` 下，排错看 `server.log` 和 `web.log`。首次启动需等待 Isaac 初始化。

## 用 Mac 上的 Skydive 测试一局

如果服务器已经在 `capx44014` 会话中等待或运行，Mac 端只需接入现有会话。将 `SERVER` 换成平时登录服务器的 SSH 地址或别名。

```sh
ssh -tt -o ExitOnForwardFailure=yes -L 127.0.0.1:8765:127.0.0.1:8765 SERVER 'tmux attach-session -t capx44014'
```

用浏览器打开终端里显示的完整 `Private link`，等到 `Connected`、`READY` 且计数为 0。只让 Skydive 看到控制台，避免把终端、历史录像和先前的任务答案提供给它。可直接给它下面这段任务指令。

> 只通过当前 CaP-X 网页的画面和按钮完成一局重量分类。抓起黑色长方体，根据可见反馈判断轻重，把轻的物块竖直放到蓝色托盘，重的竖直放到黄色托盘。每次只执行一个动作，等 READY 再操作。用两个视角检查物块是否随夹爪移动、放下后是否直立。不要重置，不要使用终端、代码或其他窗口。完成后点击 Finish task 并确认，看到 FINISHED 后停止。

完成后在服务器对应的 `runs/<episode_id>/result.json` 检查原生判分。记录每局的抓取、搬运、直立放置和最终分类结果时分开统计。已知种子 44014 适合联调，评估泛化时请使用未看过结果的新种子。tmux 里按 Ctrl+C 可关闭服务并释放 GPU，断开 SSH 本身会保留 tmux 会话。

## 选择动作

**Move** 从当前位置移动，**Pose** 前往指定位置和朝向，**Gripper** 控制夹爪。仅灯泡任务增加 **Turn** 面板。顶部始终显示夹持中心 XYZ 和实测开度 **Grip**。

快捷动作会立即执行。填写数值后需点 **Review** 检查，再点 **Execute** 执行一次。切换面板、选择步长、编辑数值和查询位姿都不会驱动机械臂。执行后等 **READY**，再用实测反馈确认结果。

- **Move → Quick move** 选择 2、5、10、50 mm 步长后，按 XYZ 的 − 或 + 沿基座轴移动，Z+ 向上。Roll、Pitch、Yaw 绕法兰局部轴转 5° 或 15°。快捷按钮的坐标系固定，不受下方数值区影响。
- **Move → Custom move** 输入带符号的平移和旋转增量。XYZ 每轴最多 100 mm，Rx、Ry、Rz 每轴最多 0.5 rad，至少一轴达到 2 mm 或 0.02 rad。**World axes** 旋转会让法兰绕原点移动，**Tool axes** 使用工具坐标平移并绕法兰旋转。确认前检查预计落点。**Last shift** 显示夹持中心在基座坐标中的实测位移。
- **Pose** 指定绝对位置和朝向。**Use current** 读入实测位姿。XYZ 相对机器人基座，方向四元数按 WXYZ 填写。**Flange** 指手腕法兰，**Gripper center** 指夹持中心。两者相隔约 131 mm，方向随手腕变化。切换参考点会重新填入当前抓取建议或实测位姿，先选参考点再编辑。**Approach** 是原生规划器的接近距离，0 表示直接规划。确认窗口同时给出法兰和夹持中心目标。
- **Read object** 查询上表中的物体原点、朝向和可用的包围盒尺寸。**Get grasp** 仅适用于可抓取对象，会填入原生建议的法兰位姿，不闭爪也不保证无碰撞。画面变化后重新查询。
- 弹力带由环境预接近把手，初始夹爪张开。界面不显示真实张力。相同绝对位姿可以在每次 READY 后再次手动提交；没有自动重复、补偿或保力。**Finish task** 先执行原生提交，再读原生判分。
- 灯泡 **Turn** 手动填写角度、步数和可选进给量，审核后执行一次。进给留空为纯旋转，显式 0 为零进给伺服，正值下降、负值上升。普通快捷旋转不会自动进给。判分不触发终局回顾动作。
- **Gripper → Quick grip** 的 **Full open** 和 **Auto close** 直接执行全开和自适应闭爪。上方三个深度预设只用于 **Auto close**。
- **Gripper → Set opening** 指定绝对开度。按 **Use current** 读入实测值，±2% 每次只调整输入框两个百分点，也可键入小数。**Custom close** 接受大于 0 且小于 34 mm 的凝胶深度阈值。越小通常夹得越紧。接触可能阻止夹爪到达设定值。开度和回执都不能证明夹住了物体。

## 相机与操作反馈

1. 等 **READY**。主图默认是第三人称相机，点副图右上角的双箭头交换视角。画面跟随仿真步更新，空闲时保持当前帧。上方计时器为从初始化结束算起的仿真时间。
2. 主图点选平坦表面会预览夹持中心的目标 XYZ，不会立刻移动。**Move above point** 会先升高、横移、再悬停在表面上方 40 mm，保持当前姿态。点选用当前帧内参、外参和对齐深度，边缘、缺失深度、过期或越界的点会被拒绝。选择点不含自动抓取。路径仅做工作区和分段到位检查，没有完整避障。
3. 每次只执行一条指令，动作中锁定操作。历史显示请求、实测单轴位移或开度、耗时。收不到回执时进入 **UNKNOWN**，点 **Verify state** 重新读状态，不会重放动作。断线期间已提交的动作可能继续执行。当前没有动作中途急停。若重置中断进入 **ERROR**，重启会话。
4. **Reset** 会保存当前回合并按同一种子重置。**Finish task** 会请求原生终局判分并封存录像，结果保存在服务器。底层夹爪沿用环境局部自适应控制。

## 统一动作接口

网页和程序使用同一套 `/api/v1` 接口。请求携带 `Authorization: Bearer <会话密钥>`。浏览器持有控制权时其他写请求返回 409。程序需要控制时先关闭网页，以下例子在服务器项目目录执行，会实际向上移动 5 mm。

```sh
"${OPENTAC_HOME:-/mnt/data/$(id -un)/opentacbench}/cap-agent0-baselines/client-env/bin/python" - <<'PY'
import json, time, uuid
from pathlib import Path
import requests
opts = json.loads(Path(".runtime/owner.json").read_text())
url = f"http://127.0.0.1:{opts['web']}/api/v1"
client = requests.Session()
client.trust_env = False
key = (Path(opts["dir"]) / "web.key").read_text().strip()
client.headers["Authorization"] = "Bearer " + key
state = client.get(url + "/state", timeout=5).json()
assert state["status"] == "READY" and state["connected"]
cmd = uuid.uuid4().hex
response = client.post(url + "/actions", timeout=8, json={
    "episode_id": state["episode_id"], "frame_seq": state["frame"]["seq"],
    "command_id": cmd, "action": "move_delta", "params": {"dz": 0.005}
})
response.raise_for_status()
while True:
    receipt = client.get(url + "/actions/" + cmd, timeout=5)
    receipt.raise_for_status()
    if receipt.json()["status"] != "EXECUTING":
        print(receipt.json())
        break
    time.sleep(.25)
PY
```

接口单位为米和弧度，四元数顺序为 WXYZ。每次新操作生成唯一 `command_id`。相同 ID 和相同内容返回原回执，内容改变时拒绝。HTTP 202 表示已接收，最终状态看 `GET /actions/{command_id}`。若请求超时，先查原 ID，不要用新 ID 重发。

| 动作 | params |
| --- | --- |
| `move_delta` | `dx, dy, dz, drx, dry, drz`，缺省分量为 0，`coord` 可选 `world` 或 `ee` |
| `goto_pose` | `position` 和 `quaternion_wxyz` 指定位姿，`reference` 默认 `flange`，可选 `centre`，`z_approach` 默认为 0 |
| `rotate_ee` | `axis` 为 `x/y/z`，`angle_rad` 最大绝对值 0.5 |
| `rotate_gripper` | 仅灯泡，非零 `angle_rad` 最大绝对值 2π，整数 `steps` 范围 1–800，选填 `feed_lead_m`（米/圈），由服务端固定对象 |
| `open_gripper` | 缺省全开，可传归一化 `position` |
| `close_gripper` | 缺省沿用 26 mm。自适应闭爪可传 `{"force_threshold":28.5,"use_adaptive_grasp":true}`。仅传 `position` 则按归一化开度控制，范围 0 到 1 |
| `move_to_point` | `preview_id` 取自本回合当前帧的选点响应 `id` |

- `GET /state` 读取当前状态和最近回执，`GET /capabilities` 查询能力和范围。
- `GET /ee_pose` 读取法兰位置、WXYZ、夹持中心和开度。
- `POST /object_pose` 和 `POST /grasp_pose` 传 `episode_id, frame_seq, object_name`，只查询当前帧。几何查询计入辅助标记，不计入动作数。
- `POST /plan` 传 `episode_id, frame_seq, action, params` 校验数值动作，检查工作区并换算坐标。不会运行轨迹规划或驱动机械臂。正式执行仍须向 `POST /actions` 提交同一帧和参数，另带唯一 `command_id`。
- `POST /preview` 传 `episode_id, frame_seq, camera, x, y`。相机为 `head` 或 `wrist`，坐标按原图像素，原点在左上角。传 `clear: true` 可取消选点。
- `POST /finish`、`POST /reset`、`POST /reconcile` 传 `episode_id, command_id`，重置另带 `seed`。
- `POST /switch` 传 `episode_id, frame_seq, command_id, task, seed, tactile_mode`。重启后以新回合的 `GET /state` 为准，旧动作回执不跨进程。当前任务的可用对象和抓取对象分别见 `objects`、`grasps`。
- 网页通过 `/api/v1/stream` WebSocket 接收状态和可用的场景 JPEG（盲盒为零张）。触觉模式随后依次追加左右指 PNG，长度由每指的 `png_bytes` 指定，缺失时为 0。仿真只在 Kit 主线程采样，后台编码和发送，原始相机深度只在服务器计算选点。相机只在动作推进或边界刷新时更新。

## 回放 SkillOpt 动作

网页的 **Gripper → Quick grip** 区域可以选择 26、27、28.5 mm，再点 **Auto close**。数值指凝胶深度目标，单位是毫米。目标越小一般压得越深。启用触觉时可在 **Fingertip sensors** 核对实际深度。

在服务器的项目目录中将 `LOG` 改为实际轨迹文件路径，执行以下命令可离线检查种子、动作数量、参数映射和闭爪目标。

```sh
WEBPY="${OPENTAC_HOME:-/mnt/data/$(id -un)/opentacbench}/cap-agent0-baselines/client-env/bin/python"
LOG=/path/to/attempt_001/private_actions.jsonl
"$WEBPY" scripts/replay.py "$LOG"
```

要在仿真中执行，先在另一终端运行 `./scripts/start.sh --seed 44014`，等待启动完成，保留空白回合并关闭控制网页。回到上面设置变量的终端运行以下命令。

```sh
"$WEBPY" scripts/replay.py "$LOG" --execute
```

回放从同种子重置开始，顺序发送一次一个动作，经网页使用的同一接口执行。只解析日志中标记为 action 的操作名和参数，不运行历史代码，也不按历史观测、标签或评分选择动作。当前只支持本任务的绝对位姿、平移和夹爪参数，含旋转增量、接近段或复合控制等无法等价转换的轨迹会被拒绝。

首个失败或不确定回执会中断序列。全部执行完才请求原生判分。程序退出码 0 表示动作已完整执行且仿真端日志匹配，任务判分见 `result.json`。回放打印的回合目录下，`comparison.jsonl` 按步列出源参数和实际接收参数，第 0 行对应重置，`replay.json` 汇总动作验证结果。测试结束后用 Ctrl+C 关闭服务。

回放的单位是动作。原始日志不包含逐物理步的关节指令。移动时会重新规划路径，闭爪时触觉伺服会根据当下读数调整开度。比如 `force_threshold=28.5` 表示触觉深度目标，不能当作两指间距。相同指令的物理步数和耗时都可能变化。

无界面启动时会显式打开 PhysX 场景查询，供 TacEx 给两侧指尖绑定软垫。服务启动前检查两侧的绑定点数量。关闭 Kit 网络推流仍能正常绑定。启动选项 `--native-render` 保留任务原生刷新频率，减少动作期间的 GUI 画面。`--skillopt-kit` 使用历史实验同名相机 Kit，保持网络推流关闭。两者默认不启用。

本机排查时可用 `VISION_TRACE_PHYSICS=1 ./scripts/start.sh --seed 44014`。逐步关节目标、已有传感器读数、渲染耗时和物体位置仅写入会话私有目录的 `physics.private.jsonl`，不通过网页接口传输。该开关默认关闭，采样本身也有开销。对照实验应使用一致的采样设置。

## 录像、复查和测试

每回合写入 `runs/<episode_id>/`。H.264 回放为 `gui.mp4` 和实际存在的 `external.mp4`、`wrist.mp4`。盲盒的外部观察录像仅留在服务器，绝不进入网页或 GUI 回放，不合成腕部视频。GUI 由网页和记录的公开状态重绘，不录制 Mac 桌面、鼠标或浏览器地址栏。10 fps 是回放帧率，超过两秒的静止间隔被缩短，不能用视频长度衡量实际耗时。

- `actions.jsonl` 记录动作与回执，`states.jsonl` 记录画面序号、状态和时间，`.frames/` 保留相机 JPEG，`config.json` 保存参数。
- `result.json` 中的 `wall_time_s` 和 `sim_time_s` 分别是实际耗时和仿真时间。只有 `verified=true` 时才有可用的原生判分，`completed` 是任务结果。单动作 `COMPLETED` 仅表示动作执行通过。
- `physics_steps` 为初始化后原生物理步索引的差值，取不到则为 null。`command_count` 统计手动运动命令，`action_requests` 统计实际发出的运动分段请求（含失败），`ui_interactions` 统计窗口上报的按钮、选点、换视角和表单变更，不统计刷新。三个计数互不替代。
- 导出进度见 `export.log`。必要时运行 `./scripts/export.sh "$PWD/runs/<episode_id>"` 重建视频。

以下检查在项目目录执行，不会启动仿真或发送机器人动作。重新编译前端需要 TypeScript，构建脚本会优先复用本地 KinEx 的编译器，也可以使用系统路径中的 `tsc`。

```sh
./scripts/build.sh
WEBPY="${OPENTAC_HOME:-/mnt/data/$(id -un)/opentacbench}/cap-agent0-baselines/client-env/bin/python"
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 "$WEBPY" -m pytest -q tests
NODE_PATH="$PWD/.runtime/tools/node_modules" node tests/gui.cjs
```
