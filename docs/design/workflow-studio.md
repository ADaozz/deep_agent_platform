# Workflow Studio · 设计

编辑器使用 React Flow 和 ELK Worker。节点卡片只保留名称、类型、状态及必要动作，输入、输出、引用、错误、重试进入单选 Inspector。草稿编辑操作写入可撤销 patch 栈，发布版本只读。生成中按版本应用增量，出现本地编辑冲突则暂停合并。

PENDING 和 READY 用中性边框，RUNNING 仅当前节点用加载图标，WAITING_INPUT 和 WAITING_APPROVAL 提供操作入口，COMPLETED 显示小勾，FAILED 定位原因，SKIPPED 淡化，CANCELLED 静态终止。状态文字也供辅助技术读取。仅活动边允许动效。缩小画布时保留键盘节点列表。

验收以带并行、条件、审批、知识检索和文件输出的已发布工作流为准。Pro 模板需单独核对授权，未引入项目。
