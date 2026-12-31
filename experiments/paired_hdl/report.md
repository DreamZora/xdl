# 从封存记录复算配对结果

在仓库根运行，使用 Python 3.10+ 标准库。参数目录中须有收卷生成的 `attempts.jsonl`。仅在副本中生成结果，不执行答卷、不重测时间。改名前的原始记录使用 `xdl`，新记录使用 `xumi`；不得混合两类会话。

```sh
python3 -B -m experiments.paired_hdl.report /path/to/answers
```

- `samples.csv` 每个会话一行，以 `id` 回查每次提交。没有交稿的会话也保留。未测的时刻或修改位置为空。
- `summary.json` 的 `by_language` 按语言合计，`by_task` 分题重复同一口径。每个题目、轮次须有四种语言各一行，未作答用空事件表。还须对照原始派题表核对题数和轮数，整题缺失不能从答卷发现。缺少等价路径的需求在报告另列。
- `pairs` 只比较同题、同轮、两边都按时完成的会话。每组先列可比对数 `n`，再列两边的中位数、逐对计算**右减左**的差值中位数和各自数值更低的对数。无可比对时只列 `n=0`。各组成功子集可能不同，不能拿一组的中位数给另一组排名。

## 怎样读成功率和漏检

以分配的会话数 `sessions` 为分母。首稿通过公开配置的编译与综合检查计入 `first_compile`，再通过公开行为和硬件预算检查计入 `first_public`。只有同一稿同时通过公开与独立检查且在 900 秒内验完，才算交付。首稿交付看 `first_verified`，最多两次修正后的总交付看 `completed`。超时和未交稿仍在分母中；`late` 仅表示末稿验完已过期限。

- `attempts`、`corrections` 分别计提交和额外修正的稿数。`scope_errors` 计越过准许修改范围的稿件；`compiled_wrong` 计范围内、公开与隐藏配置均能编译但行为或预算不合格的稿件。
- 公开通过即收卷。`false_accept / public` 表示公开检查放过的稿件中有多少未通过隐藏检查。还应查原始失败记录，区分工具故障与硬件错误。`public_fail_hidden_pass` 是公开未过、隐藏通过的稿数；隐藏输入不含公开输入，不能据此认定误拒。
- `changed`、`sites`、`hunks` 为末稿相对起始源码实际触及的区域名、区域数和差异块数。它们描述本次改法，不能推断最少需要修改几处。

## 时间和上下文

所有时间均为纳秒。以打开题目为零点，`first_saved_ns` 为首稿提交，`saved_ns` 为合格稿提交，`public_ns` 为末稿公开检查结束，`elapsed_ns` 为首次按时交付。末稿独立验收的排队、执行时长分别看 `queue_ns`、`oracle_ns`。各稿公开与隐藏工具累计等待为 `tool_ns` 和 `hidden_tool_ns`，可能与下一稿编辑重叠，不从交付时间直接扣除。

`initial_bytes` 为首屏，`extra_bytes` 为 `more` 次补读合计，`visible_bytes` 还包含公开反馈。`source_bytes` 及其中的 `repeated_bytes` 按展示的源码计。公开、独立检查收到的完整工具响应分别计入 `tool_bytes`、`hidden_tool_bytes`，不与可见字节相加。汇总的 `all_median` 覆盖全部会话，`completed_median` 只覆盖按时交付。跨语言比较耗时请用 `pairs`。
