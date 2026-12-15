# 新节点默认模型显示复评

2026-12-15，范围：F004 AC-50，Platform 工作流助手节点。

新建节点在候选加载后已写入首个模型 ID，但参数容器只修改可变对象，未触发重新渲染，选择器仍显示占位文案，校验回调也保留空值。保存工作流后才显示模型。

修复仅在 `Parameter` 的 `agent_model` 分支调用已有 `onFouceUpdate` 回调；不增加候选、修改默认顺序或替换已选模型。已检查 ParameterGroup → Parameter → AssistantModelItem → AssistantModelSelect 的数据和校验路径；其他参数分支不变。

`assistantNodeDefaultModel.test.tsx` 使用真实参数容器和选择器复现：修复前默认显示断言失败；修复后立即显示及校验、隐藏已选保留、空候选三项通过。与既有候选/技能选择器测试合计 6 项通过。两文件定向 ESLint、Platform 1571 个严格文件类型检查、arch-guard 均通过。

复评未发现新的阻塞问题。109 已部署 a36a6dd414，真实页面新增节点在保存前即显示 M1，原节点保持 M1，保存后两个 ID 均为 3；测试工作流删除后返回业务码 404（HTTP 200）。见 [页面复验](./evidence/109-node-title-and-default-model-20261215.json)。
