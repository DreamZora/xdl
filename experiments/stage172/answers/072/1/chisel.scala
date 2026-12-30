import chisel3._
import chisel3.util.{Cat, RegEnable}

class Trial(w: Int, down: Boolean) extends RawModule {
  val clk = IO(Input(Clock()))
  val rst = IO(Input(Bool()))
  val capture = IO(Input(Bool()))
  val start_tick = IO(Input(UInt(w.W)))
  val end_tick = IO(Input(UInt(w.W)))
  val stamp = IO(Output(UInt((w + 1).W)))

  withClockAndReset(clk, rst) {
    // BEGIN timer
    val a = if (down) start_tick else end_tick
    val b = if (down) end_tick else start_tick
    val elapsed = Cat(a < b, a - b)
    stamp := RegEnable(elapsed, 0.U((w + 1).W), capture)
    // END timer
  }
}
