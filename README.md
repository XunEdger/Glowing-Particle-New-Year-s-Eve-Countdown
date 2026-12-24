# 流光跨年 2027

> Glowing Particle New Year's Eve Countdown

单文件 Python 跨年短片生成器：**原创画面 + 原创合成配乐**，一条命令生成 24 秒的 1080p 跨年短片。

![预览](preview/frame_10.00s.png)

- 成片：[`流光跨年2027.mp4`](流光跨年2027.mp4)（1920×1080 / 30fps / 24 秒，含配乐）
- 全部代码只有一个文件：[`liuguang_newyear.py`](liuguang_newyear.py)（930 行）

## 快速开始

只需要 Python 3.9+：

```bash
python liuguang_newyear.py
```

会在当前目录生成 `流光跨年2027.mp4`。

- 依赖只有 `numpy` 和 `Pillow`；缺依赖时脚本会自动 `pip install`（加 `--no-auto-install` 关闭）。
- 编码器按 **ffmpeg(imageio-ffmpeg) → OpenCV → GIF** 的顺序自动回退，没有 ffmpeg 也能出片（GIF 无音轨）。
- 画面元素全部是时间的解析函数（无状态），因此可以多进程并行渲染；**同一个 `--seed` 每次渲染出的画面帧逐字节一致**，默认编码参数下输出的 mp4 也逐字节一致（见「可复现性」）。

## 常用参数

```bash
python liuguang_newyear.py --out my.mp4 --seed 7 --jobs 4
python liuguang_newyear.py --still 2.5,8.2,15 --still-dir preview   # 只导出关键帧 PNG
python liuguang_newyear.py --width 960 --height 544 --fps 24        # 低配快速预览
python liuguang_newyear.py --year 2028 --bless "愿每一束流光都落在你心之所向"
python liuguang_newyear.py --brand "你的品牌"                        # 结尾小字署名
```

| 参数 | 默认值 | 说明 |
|---|---|---|
| `--out` | `流光跨年<年份>.mp4` | 输出文件 |
| `--width` / `--height` / `--fps` | 1920 / 1080 / 30 | 画幅与帧率 |
| `--seed` | 2027 | 随机种子（同种子结果一致） |
| `--jobs` | `min(8, CPU 核数)` | 并行渲染进程数 |
| `--maxrate` | 无 | 给 H.264 加码率上限（如 `14M`）；开启后文件不再逐字节可复现 |
| `--year` / `--old-year` | 2027 / 2026 | 新年 / 旧年数字 |
| `--cn` / `--en` | 新年快乐 / HAPPY NEW YEAR | 主标题与英文副标题 |
| `--bless` | 愿每一束流光，都落在你心之所向 | 结尾祝福语 |
| `--brand` | 空 | 结尾小字署名 |
| `--ffmpeg` | 自动探测 | 指定 ffmpeg 可执行文件 |
| `--no-audio` | 关 | 不合成配乐 |
| `--still` / `--still-dir` | 无 / `preview` | 只导出这些时间点（秒，逗号分隔）的 PNG |
| `--frames` | 无 | 只渲染帧区间，如 `0:240` |
| `--no-auto-install` | 关 | 缺依赖时不自动安装 |

## 可复现性

- 渲染是确定的：所有随机量都来自 `--seed` 初始化的 `numpy.random.default_rng`，画面元素是时间的解析函数，渲染出的每一帧逐字节一致（与 `--jobs` 无关）。
- 默认编码参数（libx264 `-crf 22`，不限码率）下，**同一台机器、同一 ffmpeg / x264 版本**重复渲染得到的 mp4 逐字节一致。
- 加 `--maxrate` 会启用 x264 的 VBV 码率控制；VBV 与帧线程同时工作时码率分配依赖线程时序，画面内容不变，但文件不保证逐字节一致。需要严格复现时请不要加 `--maxrate`。

## 画面结构（24 秒）

| 时间 | 画面 |
|---|---|
| 0.0 – 4.7s | 流光落下，「2026」由流光汇聚而成 |
| 4.7 – 8.0s | 倒计时 3 · 2 · 1，每次切换有冲击波 |
| 8.0 – 13.6s | 「2027」爆发成形，烟花齐放 |
| 13.6 – 20.0s | 「新年快乐」+ HAPPY NEW YEAR |
| 18.6 – 24.0s | 祝福语收尾，流光不停，淡出 |

配乐由脚本用 numpy 现场合成（44.1kHz WAV → 混入 mp4），烟花爆点与 `SHELL_TIMES` 对齐。

## 字体

文字层按顺序查找系统自带字体（macOS / Windows / Linux 都覆盖）：

- 中文：`PingFang.ttc` → `STHeiti Medium.ttc` → `Hiragino Sans GB.ttc` → `Arial Unicode.ttf` → 微软雅黑 → 黑体 → Noto Sans CJK Bold → 文泉驿正黑 → DejaVu Sans Bold
- 英文：`HelveticaNeue.ttc` → `Arial Bold` → `arialbd` → `impact` → DejaVu Sans Bold → Liberation Sans Bold

找不到可用字体时脚本会打印提示并跳过文字层（只剩流光与烟花），不会报错退出。

## 文件

```
liuguang_newyear.py      生成器（唯一源码）
流光跨年2027.mp4          示例成片（1920×1080 / 30fps / 24s，含配乐）
preview/                 关键帧预览（2.5s / 10.0s / 16.6s）
README.md
```
