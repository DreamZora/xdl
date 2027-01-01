# Ti60F225C4：设计核验与 Efinity 基准分开

**厂商实现和性能对照均为 `not_run`。** 已有 Efinity 2026.2.305 的安装介质和使用许可；本次在许可范围核对处停止，未启动厂商编译。这不是编译失败、无解或缺少许可证文件的判定。[Xumi 的 25 MHz → 2 Hz 电路](stage-194-ti60.md)已在 Actions 独立复验，从顶层驱动的 RTL 仍不等于厂家已完成布线的芯片。

[公开 Efinity 软件许可](https://www.efinixinc.com/software-license.html)第 2.1 条限定 Efinix 器件设计用途；第 2.3(d) 条限制基准结果的发布、披露及用于其他软件开发。第 2.3(c) 条另有限制，包括逆向分析工具生成的数据；第 1.12、10 条还涉及授权用户和代理接触保密材料的条件。即使是[免费且长期有效的许可](https://www.efinixinc.com/support/sw-maintenance.php)，也不能据此推定可将基准结果用于 Xumi 开发。继续[第 197 阶段对照](../experiments/stage197/efinity/plan.md)前，需由维护者确认是否有适用的另行书面授权，覆盖执行主体、比较、使用及披露范围。授权文件和受限资料留在私有环境。

## 获许可的使用者怎样自行核对 Ti60 设计

以下仅用于 Efinix 器件的普通设计验证，不采集基准数据。

1. 将[已验证的分频器和复位控制 RTL](../experiments/stage194/ti60/evidence/53207302180/)与同修订顶层、SDC 放在单独的新目录。可以在仓库根用下列命令取得当次输入。`a905e18d` 是[受测修订](../experiments/stage194/ti60/evidence/53207302180/report.json)；两份 Verilog 来自这次运行的原件。若需重新从 Xumi 生成，见[导出和位置表核验](../experiments/stage194/ti60/README.md)。
2. 在许可允许的本机隔离环境中按[接线与接口步骤](stage-194-ti60.md#efinity-对照输入)创建工程 `ti60.xml`。顶层为 `ti60`；将三份 Verilog 加入工程。保持 25 MHz 参考 B2、SW5 K13 和 D16 蓝灯 K14。K14 在 F256 是另一信号，切勿用 F256 或 C3 模型替换。此目录未包含厂商工程或外围配置。
3. 按[官方命令行手册第 4～6 页](https://www.efinixinc.com/docs/efinity-command-line-v1.1.pdf#page=4)载入环境，在工程目录执行 `efx_run.py ti60.xml --flow interface`。将实际 PLL 输出时钟与 40 ns 约束逐项核对，确认不是虚拟钟。使用 Interface Designer 生成的有效波形及约束，避免重复创建时钟，再执行 `efx_run.py ti60.xml --flow compile`。
4. 就地检查已使用的封装球、bank 和时钟，确认复位链仍为异步断言和两级同步释放。缺少外部延迟或恢复、移除检查时不能判定时序签核。保留原始报告在本机，不上传日志、安装介质或厂商产物。项目不需要执行任何编程或下载命令。

在第 1 步使用的 Linux 命令：

```sh
umask 077
work=$(mktemp -d /tmp/ti60-design.XXXXXXXX)
p=experiments/stage194/ti60
git show a905e18d:"$p/ti60.v" > "$work/ti60.v"
git show a905e18d:"$p/ti60.sdc" > "$work/ti60.sdc"
cp "$p/evidence/53207302180/divider.v" "$p/evidence/53207302180/startup.v" "$work/"
printf '%s\n' "$work"
```

仅核对公开输入与普通设计，不能替代 Xumi 原生器件包、独立配置读回或同质量下的九档计时。
