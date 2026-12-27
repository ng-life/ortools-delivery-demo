# OR-Tools 配送分车示例

使用 Python 3.12 和 Node.js 22 或更高版本的 Node.js。在项目根目录打开两个终端。

## 终端一 · FastAPI 后端

    python -m venv .venv
    source .venv/bin/activate
    pip install -r backend/requirements.txt
    uvicorn backend.main:app --port 8000

Windows PowerShell 激活命令为 .venv\Scripts\Activate.ps1。接口文档见 http://127.0.0.1:8000/docs 。

## 终端二 · Web 前端

    cd frontend
    npm ci
    npm run dev

打开 http://localhost:5173 。Vite 将 /api 请求转发到 8000 端口。独立部署时运行 npm run build 并托管 dist，配置反向代理将 /api/ 原路径转发至 FastAPI。

## 示例操作

- 选择车辆高亮路线。编号对应订单，配送顺序从左到右，车辆均从配送中心出发并返回。
- 在订单管理中修改重量，在参数设置中修改可用车数及单车载重。可尝试将车数调至 2 测试运力不足。刷新恢复默认数据。
- POST /api/solve 接收 JSON，例如 `{"vehicles":50,"capacity":1000}`。可选 demands 数组按订单编号提供 1500 个正整数重量（kg）。空对象使用默认配置。返回 points 坐标、demands 和 routes，path 中 0 表示仓库，meters 包含返程，load 为总载重。
- backend/main.py 定义模拟坐标与重量。每单位 20 米，以欧氏距离取整至米构造成本矩阵。沿较长坐标轴按货重比例递归分区，每区最多 5 辆车。OR-Tools 在每区 220 毫秒搜索时限内尝试最小化区内总里程。分区可能导致局部无解，限时搜索的结果也可能略有波动，每个订单必须由一辆车完整配送，车辆可闲置。平均装载率仅统计出车车辆。启发式求解不保证全局最优。
- 默认模式示意图无真实地理定位，未考虑道路、交通、时间窗或服务时间。接入真实业务时需要替换坐标、底图和路网距离矩阵。

默认使用固定随机种子生成 1500 单，重量 20–38 kg，共 43299 kg。50 辆车各限载 1000 kg。总览隐藏仓库往返线，点击车辆显示往返线和站序，车辆卡片中的数字为订单编号。总里程始终包含往返仓库距离。

### 第三阶段 · 分区并行
进程池按分区顺序汇总结果，zone 为车辆初始分区编号。环境变量 ZONE_WORKERS 控制每个 API 进程的求解进程数（默认 2，上限 8）。运行 python -m unittest discover -s tests -v 验证。

### 第四阶段 · 跨区交换
对邻近的跨区订单尝试两两互换，仅接受满足容量且总里程严格下降的方案。接口返回交换前总米数 initialMeters 和交换次数 swaps。

### 第五阶段 · 全车队优化
每单尝试一次跨车移动，比较全车队其他可用车辆的所有插入位置，保留每辆出车车辆至少一单。每车再做最多八轮有向 2-opt。afterSwapMeters 记录全车队优化前里程，moves 和 reversals 记录移动和反转次数。启发式搜索不保证全局最优。

### 第六阶段 · 真实道路距离

在项目根目录运行以下命令，然后在参数设置中选择 OSM 道路（API 传入 mode 为 road）。默认 straight 仍可离线运行。道路模式将订单位置切换为摩纳哥路网中的模拟站点，gps 按经度、纬度返回，图中只画站间连线。两种模式使用不同站点，里程不宜直接比较。

    pip install -r backend/road-requirements.txt
    curl -fL https://download.geofabrik.de/europe/monaco-latest.osm.pbf -o monaco.osm.pbf
    python -m backend.build_roads monaco.osm.pbf

来源为 [Geofabrik](https://download.geofabrik.de/europe/monaco.html) 提供的 [© OpenStreetMap contributors，ODbL](https://www.openstreetmap.org/copyright)。生成的 backend/roads.npz 在本地使用。按机动车道路类型、基本通行权限和单行方向建立有向图，在最大强连通分量抽样，Dijkstra 计算最短路米数。不含转向限制、实时交通和货车专有限行，不能用于实际导航。仅适合小型区域文件。

### 第七阶段 · 动态插单和重新调度

点击「动态调度」，填写已出发车辆编号（例如 1,3），整条已出发路线将冻结。输入重量新增一单，留空只优化未锁定的路线。模拟地图使用画布坐标，路网模式依次使用预生成的 100 个备用站点。插单后自动选中最终承运车辆。锁定仅适用于动态调度，全量重算会提示解除锁定。刷新后重置，浏览器维护本次状态。

POST /api/dispatch 接收上次规划的 mode、vehicles、capacity、demands、extra（初始为空数组），以及以下参数。

- paths 为上次 routes 各项的 path 数组，保持原车顺序。locked 为从 1 开始的车辆编号数组，每次请求都需传入。
- weight 为新增重量，模拟模式还需 point，例如 [320,185]。不传 weight 时仅重新调度。下次调度使用返回的 demands、extra 和更新后的路径。
- 服务端校验订单完整性、路线端点和载重，选择增量里程最小的可行插入位置或启用空车，再对可调车辆做全车队优化。没有直接可行位置时返回 422，不做多车腾挪。锁定由调用端声明，不含实时 GPS、部分已送达状态或多用户并发控制。

### 国内驾车矩阵 · 高德、百度、腾讯任选一家

在项目根目录复制 `.env.example` 为 `.env`，填写两项。使用后端 Web 服务密钥，开通对应接口并配置服务器出口 IP 白名单。当前适配 Key/AK 鉴权，不含额外签名模式。

    MAP_PROVIDER=amap
    MAP_KEY=替换为自己的服务端密钥

| MAP_PROVIDER | 服务 | MAP_KEY 填写内容 | 单次请求分块（起点 × 终点） |
|---|---|---|---|
| amap | 高德 v3/distance，type=1 | Web 服务 Key | 100 × 1 |
| baidu | 百度 routematrix/v2/driving | 服务端 AK | 5 × 10 |
| tencent | 腾讯 ws/distance/v1/matrix | WebService Key | 10 × 10 |

1. 更新依赖 `pip install -r backend/requirements.txt`。可先运行 `python -m backend.providers`，只请求上海一对起终点，会消耗厂商额度。
2. 重启后端，刷新网页，进入「参数设置 → 距离模式」，选择已配置的厂商。默认仍为模拟直线，打开网页不会消耗额度。环境变量优先于 .env。更换厂商后重启并刷新。
3. 核对额度、费用及数据存储许可，再确认计算。1500 单加仓库需要 2,251,500 个非对角点对，批量请求还可能包含对角线和重复点对。计费以厂商为准。可选 MAP_QPS（默认 1）限制单次构建的请求频率，点对并发额度另算。首次全量获取可能需要数小时甚至更久。保持页面打开，暂停或中断后重新提交即可续算。
4. 站点为上海模拟 GCJ-02 经纬度，在 backend/providers.py 的 sites 中生成。内部按经度、纬度存储，百度指定 gcj02，百度和腾讯请求使用纬度、经度。插单按顺序选用 100 个备用站点。距离为驾车米数，图上仅示意配送顺序。示例不提供真实客户地址导入。
5. 本地 .matrix-cache 按厂商和坐标集隔离，结果为分批获取的快照，不代表同一时刻的交通。按许可和时效要求在停服后删除缓存以刷新。未完成的矩阵不会用于求解，失败不降级到直线。新增站点只补缺失块。

GET /api/maps 只返回配置状态与厂商名称。POST /api/maps/prepare 接收例如 `{"vendor":"amap","size":1501}`，默认仅查询进度。显式附加 `"confirm":true` 才请求一个时间片，重复至 remaining 为零，再向 /api/solve 或 /api/dispatch 传相同的 mode。测试使用模拟响应，不消耗额度。

**部署注意** 本示例无用户鉴权，任何能访问准备接口的人都能触发付费请求。仅供可信环境使用，公网部署前对 API 和前端代理启用访问控制、限额及审计。不要把 .env 放入前端目录或提交到 Git。
