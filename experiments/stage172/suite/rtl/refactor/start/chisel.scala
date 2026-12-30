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
    val a = RegEnable(start_tick, 0.U(w.W), capture)
    val b = RegEnable(end_tick, 0.U(w.W), capture)
    stamp := (if (down) Cat(a < b, a - b) else Cat(b < a, b - a))
    // END timer
  }
}
