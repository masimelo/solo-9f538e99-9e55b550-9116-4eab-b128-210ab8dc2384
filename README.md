# 望远镜变形镜调镜台（Mirror Adjustment Console）

为望远镜变形镜在**更换仰角载荷 q** 或**促动器/方垫卡滞**时提供网页调镜台：
在四边固支方镜 `[0,1]²` 上求解双调和方程 `∇⁴w = q + p`，对 1～9 块边长
`0.125`、镜内不重叠方垫的出力做带限最小均方根配平，达标即挂接并显示各垫出力与
全镜 RMS；超限、垫越界、重叠或限值非正时拒收并保留原态；已挂接垫可标记卡滞、
锁死当前出力；复位清空。

页面的全部数值计算由 **C++17 求解库** `libmirror_solver.so` 完成（Python 标准库
服务仅通过 `ctypes` 调用其 JSON C ABI，不做任何数值计算），库进程峰值内存约
**9.5 MiB**（预算 32 MiB）。整个调镜台可用 **Docker Compose** 一键启动。

---

## 1. 题述验收样例的复现结果

默认网格 `grid_N=72`（每轴 72 段、71×71 内点；垫在该网格上恰为 7×7 节点 patch），
C++ 库输出与题给锚点（容差：力 ±1.2、RMS ±8e-4）对比：

| 步骤 | 量 | 题给锚点 | 本库输出 | 偏差 | 判定 |
|---|---|---:|---:|---:|:---:|
| q=1000，五垫自由挂接 | 中垫 (0.5,0.5) 出力 | −62.5 | **−62.282** | 0.218 | ✅ |
| q=1000 | 全镜 RMS | 0.0275 | **0.02757** | 6.8e-5 | ✅ |
| (0.25,0.5) 卡滞（锁 −100），q=300 | 中垫出力 | 57.4 | **57.194** | 0.206 | ✅ |
| q=300 | 全镜 RMS | 0.0214 | **0.02151** | 1.1e-4 | ✅ |
| 同卡滞，q=−200 | 最优 RMS（仍超限拒收） | 0.0423 | **0.04252** | 2.2e-4 | ✅ |

样例中 q=1000 的最优解里，四块正交外垫均饱和在 `−F = −100`，中垫为
`−62.28`；卡滞 `(0.25,0.5)` 后 q=300 的自由垫最优出力为
中垫 `+57.19`、对侧垫 `−79.20`、两块纵向垫 `−38.03`。q=−200 时即使把剩余垫
推到限幅，最小可达 RMS 仍为 0.0425 > 0.035，接口返回 `accepted=false`。

`tests/selfcheck.py` 对 HTTP 服务跑 **44 项**断言、对 C++ CLI 跑 **26 项**断言，
全部通过；最近一次报告见 `tests/selfcheck-report.json`（HTTP 模式，含状态机与
拒收保留原态检查）。

---

## 2. 快速开始

### 方式 A：Docker Compose（推荐，题目要求）

```bash
cd /workspace
docker compose up --build
# 浏览器打开 http://127.0.0.1:8080
```

- 服务监听容器内 `0.0.0.0:8080`，宿主机映射 `8080:8080`。
- 镜像内多阶段构建：builder 安装 `g++ make python3` 编译库，runtime 只保留
  `python3` 与构建产物；带 `/api/health` 健康检查。
- 停止：`docker compose down`。
- 若端口被占用，可改 `docker-compose.yml` 的端口映射或设置 `PORT`。

### 方式 B：本机直接运行（无需 Docker、无第三方 Python 依赖）

```bash
make -C cpp            # 产出 cpp/build/libmirror_solver.so 与 mirror_solver_cli
python3 server/app.py  # 默认 http://0.0.0.0:8080 （可用 PORT / MIRROR_HOST 覆盖）
```

仅需 `g++`（C++17）、`make`、Python 3.10+ 标准库。

### 页面操作

1. 打开页面即预填题述五垫十字布局、`F=100`、RMS 上限 `0.035`、`q=1000`。
2. 点 **「求解并挂接」**：C++ 库求全局带限最优；达标则绿色挂接，结果表显示每垫
   出力与配平条、RMS 进度条、挠度热力图与垫位叠加。
3. 在 `(0.25,0.5)` 那一行点 **「标卡滞」**：该垫当前出力（−100）被锁死，状态变
   红色「卡滞 · 锁死」。
4. 把 q 改为 `300` 再求解：得到中垫约 `+57.2`、RMS 约 `0.0215` 的挂接。
5. 把 q 改为 `−200` 再求解：出现橙色「超限拒收候选」块（候选 RMS 约 `0.0425`），
   结果区与会话状态**仍保持 q=300 的挂接**；事件日志记录拒收。
6. **「复位清空」**清除挂接结果与全部卡滞；**「载入验收样例」**恢复默认布局。
   也可添加/删除垫（1～9）、修改中心与限值；非法输入（越界/重叠/F≤0/上限≤0）
   会被拒收并提示中文原因，已提交状态不变。

---

## 3. 供试验台调用的 C++ 求解库

三种等价调用方式，数值同一份实现：

### 3.1 HTTP（调镜台服务）

```bash
curl -s http://127.0.0.1:8080/api/solve \
  -H 'Content-Type: application/json' \
  -d @samples/req_A_q1000.json
```

`POST /api/solve` 为**无状态**接口，请求体即库的 JSON 协议，响应原样返回库 JSON。
会话型端点（页面使用，便于试验台验证状态机）：

| 方法/路径 | 作用 |
|---|---|
| `GET  /api/health` | 健康检查、库版本与路径、内存预算 |
| `POST /api/solve` | 无状态求解/校验（试验台主入口） |
| `GET  /api/console/state` | 读取会话配置、已挂接结果、事件日志 |
| `POST /api/console/engage` | `{q, F?, rms_limit?, pads?}`；校验+求解，仅在 `accepted=true` 时提交 |
| `POST /api/console/stick` | `{index}` 将已挂接的第 index 块垫标卡滞并锁死当前出力 |
| `POST /api/console/unstick` | `{index}` 解除卡滞 |
| `POST /api/console/reset` | 清空挂接与卡滞（保留垫位/限值） |
| `POST /api/console/defaults` | 恢复题述五垫样例 |

`/api/console/engage` 的响应在外层包了 `committed`（是否提交新状态）与 `state`
（当前会话快照）；超限返回 `committed:false, accepted:false`，参数/几何非法返回
`ok:false` + `error_code`，两种情况服务端原状态都不变。

### 3.2 命令行

```bash
cpp/build/mirror_solver_cli samples/req_A_q1000.json   # 文件参数
cat samples/req_B_q300_stick_P1.json | cpp/build/mirror_solver_cli -
cpp/build/mirror_solver_cli --version
```

标准输出为响应 JSON；领域性拒收/校验失败也是带 `ok:false` 的 JSON（退出码 0），
仅用法/IO 错误返回非零。

### 3.3 C ABI（链接 `libmirror_solver.so`）

```c
#include "mirror_solver.h"
char *resp = mirror_solve_json("{\"q\":1000,\"F\":100,\"rms_limit\":0.035,"
                               "\"pads\":[{\"x\":0.5,\"y\":0.5}]}");
printf("%s\n", resp);
mirror_free_string(resp);
```

Python 侧经 `ctypes` 调用见 `server/solver_client.py`（服务进程即如此使用库）。
仓库还附带一个最小原生 C 试验台调用示例 `cpp/bench_example.c`（`make -C cpp all`
会构建 `cpp/build/bench_example`），可直接链接 `.so` 批量跑请求文件：

```bash
cpp/build/bench_example samples/req_A_q1000.json \
                         samples/req_B_q300_stick_P1.json \
                         samples/req_C_q-200_stick_P1.json
```

### 请求 / 响应 JSON 协议

请求字段（除 `pads` 外均可省略，默认 `F=100, rms_limit=0.035, grid_N=72`）：

```json
{
  "q": 1000.0,
  "F": 100.0,
  "rms_limit": 0.035,
  "grid_N": 72,
  "include_field": true,
  "validate_only": false,
  "pads": [
    {"x": 0.5, "y": 0.5, "stuck": false, "locked_force": null},
    {"x": 0.25, "y": 0.5, "stuck": true, "locked_force": -100.0}
  ]
}
```

- 垫出力 `f_k` 是**总力**（区间 `[-F,F]`），在垫面积 `0.125²` 上均摊为压力
  `f_k/0.125²`，与 q 同量纲、同向为正。
- 卡滞垫 `stuck:true` 时 `locked_force` 为锁死的当前出力，优化器不改变它；
  非卡滞垫由优化器在 `[-F,F]` 内求最优。
- `grid_N` 允许 `[12,96]`（默认 72）；`include_field:true` 时返回
  `field`（`field_n×field_n` 行优先，索引 `ix*n+iy`，`ix` 沿 x、`iy` 沿 y）。

成功响应关键字段：`ok, accepted, rms, rms_min, forces[], pads[]
（含每垫 force/stuck/locked_force）, field, field_n, grid_N, elapsed_ms,
memory_peak_kb, version`。失败响应：`{"ok":false,"error_code":"...","error":"..."}`，
错误码包括 `bad_json / invalid_pad_count / invalid_limit / invalid_q /
invalid_grid / pad_out_of_bounds / pad_overlap / invalid_locked_force /
solver_error`。

---

## 4. 数值方法与实现要点

- **离散**：单位方镜上用 13 点双调和差分模板
  （中心 20；轴向邻点 −8；对角 +2；二距轴向 +1），`S w = h⁴ f`；四边 `w=0`
  为边界节点，固支导数条件 `∂w/∂n=0` 用镜像节点 `w_{-1}=w_1`（二阶）实现。
  矩阵对称正定（已用 Cholesky 成功分解与稠密 SPD 校验确认）。
- **求解**：按自然行序把矩阵存入对称带形（半带宽 `2(N−1)`），做一次**带形
  Cholesky**，之后对单位 q 与每块垫的单位出力基向量做前/后 substitution。
  默认 N=72 时带存储约 5.8 MB，CLI 进程 `VmHWM` 约 9.5 MB；N 上限 96 时带存储
  约 14 MB，保证 32 MiB 内存预算。
- **优化**：线性叠加 `w = q·z_q + Σ f_k·z_k`，目标
  `RMS² = h² Σ w²`（公共正因子不影响最优解）。卡滞垫贡献并入常数项；对至多 9
  个自由变量，枚举每个变量的「内部 / 下界 −F / 上界 +F」状态（≤3⁹=19683），
  对内部子集解小规模对称方程、校验界内，取目标最小的可行候选——即盒约束最小二乘
  的**全局最优**（与 SciPy `lsq_linear` BVLS 结果一致到 1e-6）。
- **RMS 积分**：节点矩形求积 `√(h² Σ_interior w²)`（边界 w=0）。
- **校验顺序**：JSON/类型 → 垫数量 1..9 → F 与 RMS 上限为正有限值 → 网格范围
  → 每垫完全在镜内（中心 `[0.0625,0.9375]`，1e-9 容差）→ 两两正面积重叠
  （`|dx|<0.125 且 |dy|<0.125`；边相切放行）→ 卡滞锁值在 `[-F,F]`。

> 关于网格选择：题给锚点与本离散在 N=8k 且 k 为奇数的对齐族（垫边落在半网格
> 上、每垫映射为 k×k 节点）的收敛极限一致；N=72（k=9）在全部五个锚点上的
> 归一化误差均小于容差的 30%。库同时允许试验台用 `grid_N` 改变分辨率。

---

## 5. 自测脚本

```bash
# 对正在运行的 Compose/HTTP 服务跑全部 44 项（含状态机、静态页、内存）
python3 tests/selfcheck.py --base-url http://127.0.0.1:8080

# 不依赖服务，直接驱动 C++ CLI（26 项）
python3 tests/selfcheck.py --mode cli

# 或一键构建 + 自动选择 HTTP/CLI
tests/run_check.sh
```

选项：`--out-dir DIR`（逐例请求/响应 JSON 批输出；缺省在
`/tmp/solo-check.XXXXXXXX` 建私有临时目录，结束自动清理，`--keep-temp` 保留）、
`--report PATH`（默认写 `tests/selfcheck-report.json`）、`--mode auto|http|cli`、
`--cli PATH`。脚本仅用 Python 标准库，退出码 0 表示全部通过。

---

## 6. 目录结构

```
/workspace
├── Dockerfile                 # 多阶段：g++ 构建 → 精简 python3 运行镜像
├── docker-compose.yml         # 一键启动 8080
├── .dockerignore
├── Makefile                   # build / run / check / docker 目标
├── README.md
├── cpp/
│   ├── mirror_solver.h        # C ABI 声明（mirror_solve_json ...）
│   ├── mirror_solver.cpp     # 差分矩阵 + 带形 Cholesky + 全局盒 QP + 校验 + JSON
│   ├── json_min.h             # 无依赖 JSON 解析/序列化
│   ├── cli.cpp                # mirror_solver_cli（JSON 命令行）
│   ├── bench_example.c         # 原生 C 试验台调用示例（链接 .so）
│   ├── Makefile               # 产出 build/libmirror_solver.so、CLI、bench_example
│   └── CMakeLists.txt         # 可选的 CMake 构建
├── server/
│   ├── app.py                 # 标准库 HTTP 服务 + 控制台状态机 + 静态页
│   └── solver_client.py       # ctypes 加载 C++ 库
├── web/
│   ├── index.html             # 调镜台页面（中文）
│   ├── app.js                 # 垫表/求解/卡滞/复位/热力图/事件流
│   └── styles.css
├── samples/                   # 题述三步样例请求（A/B/C）
└── tests/
    ├── selfcheck.py           # 验收自测（HTTP + CLI，44/26 断言）
    ├── run_check.sh
    └── selfcheck-report.json  # 最近一次 HTTP 全量报告（44/44）
```

## 7. 运行依赖

- 构建 C++ 库：`g++`（C++17）与 `make`；CMake 为可选替代。
- 运行服务：Python 3.10+ 标准库（无需 pip 安装任何包）；库为自带 JSON 解析的
  独立 `.so`，无第三方数值依赖。
- 容器：Docker + Docker Compose（`docker compose` 插件或 `docker-compose`）。
