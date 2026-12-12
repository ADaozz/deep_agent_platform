# 视觉与交互基线

以 apps/web/src/app/globals.css 为颜色、字体、圆角和焦点的权威来源。背景用 background，阅读区用 muted 的低对比变体，浮层用 popover，次要信息用 muted-foreground，危险动作使用 destructive。正文优先 Geist 和系统中文字体。图标使用 Lucide。Rare UI 保留交互细节，shadcn 使用同一套 token 和 Base UI。

桌面保留常驻侧栏和独立阅读区，宽度低于 64rem 时改为顶部入口与按需导航。输入区按容器宽度收起提示和模型长名，图标保持可访问名称。正文长标识符允许折行，文件名可截断，操作与文件大小保持可读。键盘焦点、深色、短视口、320px 与 125% 字体列为回归场景。

弹窗经 ModalHost 或受控 open/onOpenChange API 管理，提交、撤销与关闭分别处理。默认对话不滚动整个页面。动效不参与状态判定，优先响应减少动态效果偏好。
