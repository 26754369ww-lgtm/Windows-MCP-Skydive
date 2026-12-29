<div align="center">

<img src="./docs/media/skydive_hero.png" alt="Windows-MCP Skydive 极速增强版" width="100%" />

# 🪟 Windows-MCP · Skydive 极速增强版

**面向 AI Agent 的 Windows 桌面控制 20 轮硬核性能与交互重构**

[English](./README.md) | 简体中文 | [架构深潜与 20 轮实测报告](./docs/SKYDIVE_ARCHITECTURE_AND_BENCHMARKS.md) | [上游原版 README](./README_UPSTREAM.md)

</div>

---

> ### 🙏 原作者与上游开源声明
>
> 本项目是基于开源项目 **[CursorTouch/Windows-MCP](https://github.com/CursorTouch/Windows-MCP)** 进行的 20 轮深度性能与交互优化衍生版（Skydive Edition）。
>
> - **原项目仓库**：[https://github.com/CursorTouch/Windows-MCP](https://github.com/CursorTouch/Windows-MCP)
> - **原作者**：**Jeomon George** 与 **CursorTouch** 团队
> - **开源协议**：沿用原项目 [MIT License](./LICENSE.md)，完整保留原始版权声明（`Copyright (c) 2025 JEOMON GEORGE`）与上游 Git 提交历史。

---

## 📊 真机实测性能对比（Stock 原版 vs Skydive R20）

<p align="center">
  <img src="./docs/media/skydive_benchmarks.png" alt="Stock vs Skydive R20 实测对比" width="100%" />
</p>

| 核心指标（`1920×1080 → 1440×900` 真机实测） | 原版 Stock | Skydive R20 | 实测提升 |
| :--- | ---: | ---: | ---: |
| **全屏截屏 + 缩放 + 编码** | `103.1 ms` / `700.5 KB`（Pillow PNG） | **`33.4 ms` / `173.7 KB`**（DXGI JPEG85） | **快 3.09× · 体积小 4.03×** |
| **无变化画面差分（C `memcmp`）** | 无此能力（R3 NumPy `31.4 ms`） | **`0.032 ms`**（32 微秒） | **提速 981×** |
| **局部脏区域 ROI 裁切** | 每次传整屏 | **`0.85 ms`** | **亚毫秒级** |
| **全局可见窗口发现** | 全树 `Snapshot`（`3~11 s`） | **`1.5 ms`**（Win32 + DWM 隐形窗过滤） | **快 >2,000×** |
| **可交互控件列表（含类型 `type`）** | 全树 `Snapshot`（`3~11 s`） | **冷扫 `334.7 ms` · 热缓存 `1.4 ms`** | **缓存提速 239×** |
| **离线中英 OCR 视觉点击（`ClickText`）** | 盲猜坐标 | **局部冷扫 `96.0 ms` · 缓存 `5.0 ms`** | 通吃网页 / Canvas / 游戏 |
| **单动作默认等待** | `500 ms`（4 处硬编码） | **`40 ms`**（单一真相源） | **快 12.5×** |
| **AI 操作结束自动退控** | 永不退出（横幅常驻） | **`3.0 s` 自动归还控制权** | 彻底告别横幅赖着不走 |
| **自动化属性与回归门禁** | 0 项 | **30 / 30 全绿（`~1.7 s`）** | 历史 Bug 全部焊死 |

---

## 🛠️ 四大 Skydive 极速工具闭环（总计 25 个 MCP 工具）

<p align="center">
  <img src="./docs/media/skydive_tools.png" alt="四大 Skydive 工具矩阵" width="100%" />
</p>

1. **`FastInvoke`（毫秒级原生 UIA，后台零抢焦点）**
   - `action="windows"`：`1.5ms` 纯 Win32 扫描所有真实可见窗口，自动剔除 `DWMWA_CLOAKED` 隐形 UWP 窗与覆盖层噪音。
   - `action="list"`（`control_type="interactive"`）：单次 `FindAllBuildCache` 同步带出控件类型 `type`（`button`/`link`/`edit`/`tab` 等）+ `1.5s` 写后自动失效缓存（热命中 `1.4ms`）。
   - 支持 `window="active"`、进程名模糊匹配，后台直调 Electron/Win32 按钮**完全不移动鼠标、不打断用户工作**。
2. **`ClickText`（离线 WinRT 中英 OCR 通用视觉点击）**
   - 攻克 Canvas / 壁纸引擎 / 游戏 / 无 UIA 网页，内置 `zh-Hans-CN` + `en-US` 离线 OCR 与 C `memcmp` 像素级缓存。
   - 支持 `near=[x, y]` 欧氏距离就近消歧、`occurrence=N`、被遮挡窗口自动置顶、最小化窗口自动 `SW_RESTORE`、以及带 `scroll_exhausted` 触底秒停的双向自动滚屏找字。
3. **`SmartAct`（三层语义闭环执行器）**
   - 一条指令自动串联：Tier 1（UIA 精确/可交互模糊）→ Tier 2（OCR 视觉点击/防输入法干扰中文粘贴输入）→ Tier 3（可选 `verify_change=True` 视觉核验 + 页面跳位自动重扫自愈重试 1 次）。
4. **`BatchActions`（单往返编排引擎）**
   - 一次 MCP 往返串联点击、中文极速粘贴、快捷键、滚屏、窗口切换、`wait_element`（后台安全 UIA 等待元素出现/消失）、`wait_text`（`memcmp` 门控 OCR 等待文案出现/消失）、`wait_change`、`wait_stable`，并支持末尾附带局部 ROI 差分截屏。

---

## ⚡ 快速安装与 MCP 配置

```powershell
git clone https://github.com/26754369ww-lgtm/Windows-MCP-Skydive.git
cd Windows-MCP-Skydive
uv sync
```

（可选，为 `ClickText` 启用离线 WinRT 中英 OCR）：
```powershell
uv pip install winrt-Windows.Media.Ocr winrt-Windows.Graphics.Imaging winrt-Windows.Storage.Streams winrt-Windows.Globalization
```

在 MCP 客户端配置中加入：

```json
{
  "mcpServers": {
    "windows_mcp": {
      "command": "<你的仓库路径>\\.venv\\Scripts\\windows-mcp.exe",
      "args": ["serve", "--transport", "stdio", "--control-idle-timeout", "1.5", "--language", "zh-CN"],
      "env": {
        "WINDOWS_MCP_SCREENSHOT_BACKEND": "auto",
        "WINDOWS_MCP_DXCAM_IDLE_SECONDS": "180",
        "WINDOWS_MCP_IMAGE_FORMAT": "jpeg",
        "WINDOWS_MCP_IMAGE_QUALITY": "85",
        "WINDOWS_MCP_SKIP_DESKTOP_ICONS": "1",
        "WINDOWS_MCP_DISABLE_FLASH": "1",
        "WINDOWS_MCP_AI_AUTO_RELEASE_SECONDS": "3.0"
      }
    }
  }
}
```

一键复现本机实测与全部回归测试：
```powershell
.venv\Scripts\python.exe scripts/benchmark_skydive.py
.venv\Scripts\python.exe -m unittest tests/test_skydive_quick.py -v
```
