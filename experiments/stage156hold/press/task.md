# 只延迟压机的右路

本工程三个 press_lane 实例中，只有右路应再晚一次有效采样。保留每个实例原有的 sample 寄存器和路径。同步高复位优先，全清；右路独有的 clear 与复位效果相同，即使停采也清空右路全部历史。平时右路只在 er=1 的上升沿采样，沿后 yr 应为本次采样前最近一次有效右路采样值，历史为空则为 0；停采保持。左路和检测输出继续按各自使能沿后显示最新值。

只允许修改 press.xum、press_lane.xum。保持顶层接口、参数 W（正整数）、现有端口和实例名。给 press_lane 增加编译期参数控制是否插拍，默认不插拍；顶层只在右路开启。新增寄存器预算为 W 位（按展开后声明数计算），不得把历史放进顶层。提示：FLAG: nat = 0；if FLAG == 1 { let view = ... } else { let view = ... } 用来展开绑定，不能包裹 reg/next；可用普通子模块或生成区按需实例化延迟级。旧编译入口是 xumi press.xum --lib press_lane.xum --lib sample_delay.xum --sim public.jsonl。
