# 第 139 阶段：让多种数据共用一条组合规则

**当前开发版**可从输入[推导组合函数的类型，并在数值约束下计算](stage-145.md)。下文记录第 139 阶段的显式绑定和不透明参数规则。

当一条选路规则必须同时作用于记录、补码和无符号字时，把它写成一个模块内的组合函数。调用点仍指明类型和信号来源。三份数据各走自己的选择器，不产生寄存器，也不会被编译成串行执行的共享硬件。

```xumi
module select_pair(
    in spare: bit, in a: Reading, in b: Reading,
    in da: sint[4], in db: sint[4],
    out chosen: Reading, out correction: sint[4]
) {
    struct Reading { id: uint[3], fault: bit }

    fn pick[T: type](take_b: bit, left: T, right: T) -> T {
        return take_b ? right : left
    }

    drive chosen = pick[T = Reading](spare, a, b)
    drive correction = pick[T = sint[4]](spare, da, db)
}
```

将信号 `b` 换成同宽的 `db` 会报 `E_TYPE`。交换 `a` 和 `b` 则仍然合法，需用行为预期确定主备关系。两条规则若会独立修改，保留两个普通函数。涉及流水、端口、状态或需要跨文件复用时，用[参数化模块](stage-131-types.md)。

## 函数知道什么

- 每个形参都要在调用点按名传入。多个形参顺序不限，例如[日志去重](../experiments/stage139functions/generic/journal.xum)中的 `repeated[V = uint[W], K = Key](origin, key_q, message, code_q)`。缺少或多写报 `E_PARAM`，重复报 `E_DUP`。位宽是调用方的常量表达式，可以使用静态循环下标。
- `type` 接受模块内记录、枚举、数组、基础字以及已绑定形参。`type(word)` 限制为 `bit`、`uint[W]` 或 `sint[W]`，也可单独限定 `bit`、`uint`、`sint`、`struct`、`enum`、`array`。不匹配报 `E_CONSTRAINT`，同时定位调用点和声明。将函数形参转发给更严格的形参时，前者的约束必须已经足够。例如 `type(sint)` 能传给 `type(word)`，反过来不行。
- 函数可转发、选择、判等或判不等，也可返回 `T.zero`。它表示全零位型，枚举对应第一项；若已有 `enum Mode { first, zero, last }`，则具体的 `Mode.zero` 仍为编码 1。即使实参完全相同，两个不同形参也不能在函数体里混用。
- 限制类别不开放字段、下标、算术或任意位串转换。函数形参不允许 `pack(x)`、`$packed_width(T)`；在知道具体表示的调用者中使用。模块形参的[原有规则](stage-131-types.md#声明和约束)不变。数值常量计算仍用 `const fn`，不把硬件函数当作常量函数。

每个函数在不含外部信号的作用域内检查一次，包括未调用的声明。展开时，在检查过的组合图中替换依赖类型形参的节点，基础字恢复位宽和符号，具名结果恢复调用方布局。调用域和函数内各表达式的源码位置保留。调用环报 `E_RECURSION`，所有组合函数共享 262,144 单位的展开预算。

## 四轮结果与复跑

1. [专项测试](../tests/generic_functions.rs)覆盖同宽错型、实参错类、越权访问、不同模块形参绑定同一硬件字、枚举编码、生成下标、热改宽与撤回。编辑器分别定位 `pick[T = T]` 的形参和调用方类型。调试构建曾在 2 MiB 栈上解析 95 层嵌套时耗尽栈；`2829cf53` 将带类型调用与普通原子分开解析，并缩小展开时的递归栈帧。96 层调用成功，1,024 层嵌套按原上限报 `E_LIMIT`，类型实参中的嵌套也受限。
2. [运动控制与日志去重](../experiments/stage139functions/README.md)各对照显式写法，七档合计每种写法 2,962 拍。两种 RTL、两级 RTLIL 综合前后共 112 条轨迹均符合独立预期。同档的触发器位数、组合单元数与组合深度不变。
3. [备用读数保留题](stage-139-fn-hold.md#第三轮备用读数)在 `53c1b941` 封存，四种配置各 516 拍。改宽和换序后重新核对状态、布局、告警及首差。同宽异名和错符号在展开时拒绝。
4. [独立修改](stage-139-fn-hold.md#第四轮修改邮箱的选路和保持)给两个新会话同一条邮箱选路需求。两份首稿均过 515 拍；显式写法改五处函数，泛型写法改两处。仅一组样本。选择泛型的依据是少维护三份规则，不能由此推断人类效率或普遍提速。[冷、热编辑测量](stage-139-fn-hold.md#交错编辑实测)单列。

原候选 `09839f90` 冻结后完成独立迁移及修改。`2829cf53` 的公开与保留题回放和原始结果逐项一致。开发机从根目录运行：

```sh
cargo test --locked --test generic_functions --test pure_functions --test word_payloads --test editor_navigation
cargo build --release --locked
python3 -m experiments.stage139functions target/release/xumi >target/public139fn.json
diff -u experiments/stage139functions/results.json target/public139fn.json
python3 -m experiments.stage139fnhold target/release/xumi >target/hold139fn.json
diff -u experiments/stage139fnhold/results.json target/hold139fn.json
```

Python 只负责开发验收，宿主依赖见[公开对照](../experiments/stage139functions/README.md#复跑公开对照)及[独立回放](../experiments/stage139fnhold/README.md#复测两轮)。使用者直接用 `xumi` 编译和仿真。
