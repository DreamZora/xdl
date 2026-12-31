# 器材借还站：给审核回执加损坏标志

只修改给定站点 `station.xum`。保留所有参数的可配置性、就绪规则、标签环回、拒绝无效回执、满槽同沿换入和同步复位优先级。接口按原有次序增加两根引脚：在 `amount` 后加 `in flagged: bit`，在 `paid` 后加 `out alert: bit`。把 D 默认值从 3 改为 5。

- 每份有效审核回执把金额和损坏标志作为同一个具名记录 Fee 保存，定义为 `struct Fee { flagged: bit, amount: uint[W] }`。用 `Fee(flagged = flagged, amount = amount)` 构造，不另开队列或时钟。
- 关闭核销窗口（paused=1）时禁止取走或展示队首，valid、paid 和 alert 全为零；仍可发起新请求和无序接收回执。开放后展示原队首，未核销的项不得绕过。无效输出的金额和标志也须为零。
- 保持原策略。显式组保持手写账本与数组，组件组保留组件调用并使其类型参数携带 Fee。不得修改库、增加额外状态级或使用特判。数组可用 `array Fees[D]: Fee` 与 `Fees.zero`；读字段可先写 `let item = fees[head]` 再取 `item.flagged`。组件输出也可直接用 `book.dst.data.flagged`。

只读本题面和分配的起始 `station.xum`，在指定目录写回答，不读其他代码、不自行编译、不使用 git、不委派。15 分钟，首稿后最多两次根据公开检查的第一处错误修正。公开检查只用新的默认配置，通过即停止。
