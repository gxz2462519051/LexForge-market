[← 返回 LexForge](../README.md)

# 26 项技能与 MCP 服务

按 v0.4.0 的六类任务整理，跨场景条目会重复显示。点击名称可前往上游项目或服务目录。条目来自第三方，费用、数据去向和授权条件可能变化。安装前请核对当前说明。

[法规与案例](#法规与案例)　·　[合同与风控](#合同与风控)　·　[受理与起草](#受理与起草)　·　[企业尽调](#企业尽调)　·　[文档与数据](#文档与数据)　·　[协作与接入](#协作与接入)

## 法规与案例

| 名称与来源 | 类型 | 适用场景 |
|---|---|---|
| [中国法规与案例防幻觉检索（legal-research）](https://github.com/eosphoros-ai/DB-GPT/tree/main/assets/suites/legal-expert-suite/skills/legal-research) | Skill | 针对具体争点检索法律法规、司法解释与裁判案例，强制核验条文原文与效力状态，输出带来源链接与核查日期的依据表，严禁编造条号与案号。 |
| [法律之星 MCP（一站式中国法规检索）](https://www.modelscope.cn/mcp/servers/lawstar/lawstar-mcp) | MCP | 语义检索法条、精确调取现行/历史条文原文、AI 幻觉校验与法律引用 6 大工具 |
| [中国法律法规检索（开源）](https://www.modelscope.cn/mcp/servers/faize555/cn-law-hub) | MCP | 开源中国法律法规本地检索 MCP 项目，适合配合本地法规库使用 |

## 合同与风控

| 名称与来源 | 类型 | 适用场景 |
|---|---|---|
| [六维度合同深度审查（contract-review）](https://github.com/eosphoros-ai/DB-GPT/tree/main/assets/suites/legal-expert-suite/skills/contract-review) | Skill | 按委托立场逐条审查合同文本，从效力、金钱、时间、控制权、知识产权与退出六大维度识别风险，输出 P0-P3 分级清单、缺失条款检查表与可直接替换的修订措辞。 |
| [Anthropic 法务风险评估（legal-risk-assessment）](https://github.com/anthropics/knowledge-work-plugins/tree/main/legal/skills/legal-risk-assessment) | Skill | 结合影响程度与发生可能性评估风险，区分需要升级处理的事项。 |
| [法天使合同库](https://www.modelscope.cn/mcp/servers/fatianshi/fts-contract-template) | MCP | 中国专业律师团队沉淀的标准合同范本与条款参考库，起草审合同直接调取 |
| [合同审核自动核验主体](https://www.modelscope.cn/mcp/servers/Damocles24/Legal-assistant-skills) | MCP | 面向法务与律师的合同主体核验与审核辅助工具 |

## 受理与起草

| 名称与来源 | 类型 | 适用场景 |
|---|---|---|
| [法律需求受理与事实底稿（legal-intake）](https://github.com/eosphoros-ai/DB-GPT/tree/main/assets/suites/legal-expert-suite/skills/legal-intake) | Skill | 把散乱案情材料整理成结构化事实与争点摘要，明确委托立场、主体关系、时间线、诉求与缺失信息，产出后续检索、审合同和起草共用的唯一事实底稿。 |
| [律师函 / 法律意见书 / 起诉状起草（legal-drafting）](https://github.com/eosphoros-ai/DB-GPT/tree/main/assets/suites/legal-expert-suite/skills/legal-drafting) | Skill | 基于已核验的事实与法律依据起草律师函、催告函、法律意见书与起诉状要点，按固定要件组装并按三段式组织内容，未知信息保留占位符便于人工复核。 |
| [Anthropic 英文法律写作反馈（legal-writing）](https://github.com/anthropics/claude-for-legal/tree/main/law-student/skills/legal-writing) | Skill | 检查已有英文法律文稿的结构、分析深度、清晰度与引注格式，不代写或重写原稿。 |
| [中文科技周刊写作与审校（chinese-writing）](https://github.com/miantiao-me/aigc-weekly/tree/master/agent/.opencode/skills/chinese-writing) | Skill | 针对中文科技周刊进行写作与审稿。用于一般文字润色时需另行核对法律术语。 |
| [中国专利交底书与申请文件四件套](https://github.com/handsomestWei/patent-disclosure-skill/tree/main) | Skill | 中国专利实务技能：挖掘专利创新点并撰写发明/实用新型/外观设计交底书，支持改写专利申请四件套及母案分案披露核对。 |
| [法律秘书格式化服务](https://www.modelscope.cn/mcp/servers/zsq202510/law-secretary-service) | MCP | 针对中文法律文书、条款结构进行规范化整理与排版格式化 |
| [毕昇中文公文与正式 Word 生成（bisheng-docx）](https://github.com/dataelement/bisheng/tree/main/src/backend/bisheng/linsight/builtin_skills/bisheng-docx) | Skill | 专为中文办公场景设计的 Word (.docx) 技能：撰写工作报告、分析方案、会议纪要、通知公文与合同初稿，兼顾中文字体、层级编号与规范排版。 |

## 企业尽调

| 名称与来源 | 类型 | 适用场景 |
|---|---|---|
| [天眼查 MCP（企业工商与司法风控）](https://www.modelscope.cn/mcp/servers/TianYanCha/tyc-mcp) | MCP | 查询企业工商信息、股权穿透、失信被执行、司法涉诉与经营异常，审合同尽调利器 |
| [合同审核自动核验主体](https://www.modelscope.cn/mcp/servers/Damocles24/Legal-assistant-skills) | MCP | 面向法务与律师的合同主体核验与审核辅助工具 |

## 文档与数据

| 名称与来源 | 类型 | 适用场景 |
|---|---|---|
| [Anthropic 官方 Word (.docx) 深度处理](https://github.com/anthropics/skills/tree/main/skills/docx) | Skill | Anthropic 官方旗舰文档技能：创建、读取、编辑 Word (.docx/.dotx)，支持目录、页眉页脚、表格样式以及 OOXML 修订模式（Track Changes）与批注操作。 |
| [Anthropic 官方 PDF 全能处理](https://github.com/anthropics/skills/tree/main/skills/pdf) | Skill | Anthropic 官方 PDF 技能：提取文本与表格、合并/拆分卷宗、旋转页面、添加水印、填写 PDF 表单、加解密以及扫描件 OCR 处理。 |
| [Anthropic 官方 Excel (.xlsx) 表格与公式](https://github.com/anthropics/skills/tree/main/skills/xlsx) | Skill | Anthropic 官方电子表格技能：创建和编辑带动态公式、规范格式与多表联动的 .xlsx 文件，适合赔偿/违约金测算表、证据清单与尽调底稿。 |
| [Anthropic 官方 PPT (.pptx) 专业演示制作](https://github.com/anthropics/skills/tree/main/skills/pptx) | Skill | Anthropic 官方演示文稿技能：创建、重构与美化 .pptx 幻灯片，适合制作诉讼可视化图表、合规培训课件与客户汇报方案。 |
| [毕昇中文公文与正式 Word 生成（bisheng-docx）](https://github.com/dataelement/bisheng/tree/main/src/backend/bisheng/linsight/builtin_skills/bisheng-docx) | Skill | 专为中文办公场景设计的 Word (.docx) 技能：撰写工作报告、分析方案、会议纪要、通知公文与合同初稿，兼顾中文字体、层级编号与规范排版。 |
| [文档智能工具（Word 文档处理）](https://www.modelscope.cn/mcp/servers/@puchunjie/doc-tools-mcp) | MCP | 通过自然语言直接读取、创建和修改本地 Microsoft Word (.docx) 文档 |
| [Pandoc 多格式文档转换器](https://www.modelscope.cn/mcp/servers/@vivekVells/mcp-pandoc) | MCP | 保留文档结构，在 Markdown、Word (.docx)、PDF、HTML、LaTeX 之间一键互转 |
| [MCP PDF 阅读与提取器](https://www.modelscope.cn/mcp/servers/@sylphxltd/pdf-reader-mcp) | MCP | 高效安全提取本地或网络 PDF 文本、页码与元数据，配合 docling 互补使用 |

## 协作与接入

| 名称与来源 | 类型 | 适用场景 |
|---|---|---|
| [飞书云文档读写工作流（feishu-doc）](https://github.com/openclaw/openclaw/tree/main/extensions/feishu/skills/feishu-doc) | Skill | 飞书云文档读写、整理与链接解析标准工作流技能，配合飞书 MCP 使用效果更佳。 |
| [飞书 / Lark 官方 OpenAPI MCP](https://www.modelscope.cn/mcp/servers/@larksuite/lark-openapi-mcp) | MCP | 直接读写飞书云文档、知识库、多维表格、群消息与日程审批，打通团队办公流 |
| [飞书文档与日程轻量 MCP](https://www.modelscope.cn/mcp/servers/lm203688/feishu-mcp-server) | MCP | 轻量接入飞书云文档读取、消息发送、电子表格与日历事件查询 |
| [魔搭官方 MCP Server（uvx 即装即用）](https://www.modelscope.cn/mcp) | MCP | 在对话中直接检索魔搭生态模型、数据集、论文、MCP 服务与 AIGC 能力 |
