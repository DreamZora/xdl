# 第 107 阶段：在模块内选择载荷类型

候选以一个完整模板为输入，显式指定一个类型名。选择器不看字段；两项队列把原类型一直保留到寄存器和输出。在仓库根用现有的编译器检查两种调用：

```sh
mkdir -p target/stage107
d=experiments/stage107
python3 -m experiments.stage107.bind "$d/templates/choose.xum.in" Sample > target/stage107/choose_sample.xum
python3 -m experiments.stage107.bind "$d/templates/buffer.xum.in" Opcode > target/stage107/buffer_opcode.xum
target/release/xumi "$d/clients/sensor.xum" --lib target/stage107/choose_sample.xum --emit signature
target/release/xumi "$d/clients/dispatch.xum" --lib target/stage107/buffer_opcode.xum --emit signature
```

- 模板首行固定为 `module name[T: type](`，模块名用小写。调用者指定本模块内的一个完整、独立、单行 `struct` 或 `enum`，或正整数位宽的 `uint[N]`。记录字段限 `bit` 和固定十进制位宽的 `uint`。各布局名小写后必须不同，不能占用数值的 `u数字` 后缀。
- 绑定器仅替换类型标注、`$packed_width(T)` 的实参和 `zero(T)`。零值分别是全字段零、首个枚举成员和 0。未选布局行置空，不读其他声明文件。生成模块为 `name_类型小写` 或 `name_u位宽`，例如 `choose_u7`。行号保留，列号和映射按生成文件解释。
- 每个调用方仍独立定义要传递的类型，使用 `--lib` 显式加入实际叶。Rust 负责检查选中布局、状态和跨端口类型；通过某一绑定不表示其他绑定全部有效。`[T: type]` 和 `zero(T)` 仅供本实验，不是 Xumi 语法。预先生成后编译、仿真普通模块不需要 Python。
- [两项队列](templates/buffer.xum.in)无旁路；非空且下游就绪时交付，满队允许同拍替换。同步高复位清空，空队输出零值。无效枚举码原样保存，不自动赋予协议语义。状态为两份载荷加两个占用位。

硬件对照、注错和复测命令见[第 107 阶段](../../docs/stage-107.md)。
