# 能力中心设计 · Phase 5

Skills、Connectors、Credentials、Models 共享导航，分别维护状态和授权。组装根按服务端身份生成固定版本的运行清单，包含主体、分支、安装、外部身份、凭证引用、操作上限、记忆策略及预算。运行中每次调用取快照上限与当前授权的交集。

Skill 导入遵循 [Agent Skills](https://agentskills.io/specification)。上传包先限字节、文件数和解压比，隔离解包，拒绝绝对路径、越界路径、链接、设备和重复目标。校验 SKILL.md、依赖与内容摘要后发布不可变版本。执行时只复制授权版本供 SkillsMiddleware 发现。当前 materializer 只处理可信目录，不能充当上传审核器。

Connector Definition 声明协议和操作，Installation 设置可用范围，Connection 绑定外部账号，Grant 限定操作和对象。委托身份失效要求原用户重新授权。组织服务身份单独授权。MCPManager 负责协议，受控 stdio 仅在隔离 Worker 内启动。模型配置只保存 provider 与配置引用。撤权使后续使用立即失败并触发审计。
