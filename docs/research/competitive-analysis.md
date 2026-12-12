# 产品交互调研与取舍

以下为公开文档审阅与本平台的设计选择，不代表完成竞品实机对照测试。

| 参考材料 | 本平台的取舍 | 验收情形 |
|---|---|---|
| [ChatGPT Projects](https://help.openai.com/en/articles/10169521-projects-in-chatgpt) 与 [群聊说明](https://help.openai.com/en/articles/12703475-retiring-group-chats-in-chatgpt) | 对话、文件和指令按项目组织。个人记忆与群组共享分开授权 | 共享后不能检索成员私有资料 |
| [Claude Cowork](https://support.claude.com/en/articles/13345190-get-started-with-claude-cowork) 与 [Cursor 后台代理入口](https://cursor.com/docs/background-agent) | 明示可操作工作区，耗时任务允许离开页面，危险操作单独确认 | 关闭页面后继续，重连看到成果或待办 |
| [Manus 协作](https://help.manus.im/en/articles/14431752-chatting-with-manus-agent-on-slack-channels-dms-and-file-delivery) 与 [Flowith 画布](https://flowith.io/docs/en/migrate/from-flowith/) | 群聊用于委派与汇报，图谱用于关系导航和收束 | 未指名时不会唤醒所有成员 |
| [Dify Human Input](https://docs.dify.ai/en/cloud/use-dify/nodes/human-input) 与 [n8n Wait](https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-base.wait/) | 区分等待输入与权限审批。Temporal 持有等待，不要求浏览器保持连接 | 重复决定仅执行一次 |
| [Linear Inbox](https://linear.app/docs/inbox)、[Notion 共享](https://www.notion.com/help/sharing-and-permissions)、[GitHub Actions](https://docs.github.com/en/actions) | 低干扰待办、明确分享范围、运行与产物分离 | 仅需处理的任务突出，撤权后旧链接失效 |

ChatGPT Work 单独版本及 Dots 截图未在此环境中实测。Cursor 入口已有重定向，不依赖其当前功能细节。
