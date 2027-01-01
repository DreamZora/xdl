# 183 配对题的手动调度

在已有 `ci.yml` 的 `workflow_dispatch.inputs` 中增加两个可选字符串字段 `ai_action` 和 `ai_payload`。将 [jobs.yml](jobs.yml) 的 `ai183` 合并到 `jobs`。原常规编译任务的附加条件为 `!inputs.ai_action`；组合条件用括号。顶层 `concurrency.group` 末尾增加 `-${{ inputs.ai_action && github.run_id || 'normal' }}`，防止不同批次被相同分支的待运行任务替换。把接收器和这两个输入放在同一部署修订上。调用前确认本仓库默认分支已注册 CI 工作流。

只有显式 `ai_action=prepare` 构建、预检并生成可派发的公开材料。成功后 `ai_action=grade` 复用同一工作流、分支和修订的程序；`ai_payload` 由主持程序从实际交稿组装，不在 YAML 表达式、shell 参数或日志中展开。作答者使用单独目录，只能向主持器领取本题公开结果。源码和评分材料不是秘密，不能传入私有 IP 或凭据；参与者不查看远端工作流或其他编号。依赖与封卷规则见[预登记](../../experiments/stage183ai/README.md)。
