# 183 配对题的手动调度

通过 [CI 的 ai183 作业](../workflows/ci.yml)手动调度。固定同一个分支及完整源码修订，保留默认的 `validation=standard`，单独选择 `ai_action`。非空时不再构建普通回归任务。每批有独立的运行号和并发组；不同批次不会互相取代。

只有显式 `ai_action=prepare` 构建、预检并生成可派发的公开材料。成功后 `ai_action=grade` 复用同一工作流、分支和修订的程序；`ai_payload` 由主持程序从实际交稿组装，不在 YAML 表达式、shell 参数或日志中展开。作答者使用单独目录，只能向主持器领取本题公开结果。源码和评分材料不是秘密，不能传入私有 IP 或凭据；参与者不查看远端工作流或其他编号。依赖与封卷规则见[预登记](../../experiments/stage183ai/README.md)。

本轮冻结 `6a377abd`；`validation=replay-edits` 用于从包含 [53146810761 预检](https://github.com/DreamZora/xumi/actions/runs/53146810761) 正式收卷归档的提交核对每一稿。只构建静态 ORC 包。要求源码、标准库、构建输入、试题和评分程序与预检时完全一致；在后续实现上执行会拒绝。原始成绩仅按首次收卷时刻统计。
