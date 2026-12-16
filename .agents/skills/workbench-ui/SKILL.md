---
name: workbench-ui
description: 修改 MiniWorkBuddy 工作台界面时，检查中文排版、生成流程中的交互反馈、移动适配与无障碍行为。
---

# 工作台界面

先读 web/index.html、web/styles.css 对应组件及 web/app.js 中的渲染入口。沿用原生 CSS 和已有令牌。此技能供开发者使用，与生成 PPT 的 skills/ 目录分开。

- 正文 400，标签与按钮 500，卡片标题 600，页面主标题 700。中文与数字混排时检查实际换行。保留长文件名的完整 title。
- 示例卡展示主题、风格和页数。完整指令保留在 data-prompt，选择后核对输入框、素材和风格。
- 选择状态同时更新 aria-pressed 和可见标记。保留 DOM 节点与键盘焦点。抽屉关闭后恢复焦点，隐藏的控件不能参与 Tab 导航。
- 只为状态变化添加短动画。避免在每次 SSE 重绘后重播。尊重 prefers-reduced-motion，触屏无需悬停也能完成任务。
- 用 python run.py --fake 检查 390、1100、1240 和 1440 像素宽度。检查新会话顶部、移动端横滑、键盘和 Esc、生成终态、预览与排练。用 node --test tests/timing.test.js 和 pytest 回归。
