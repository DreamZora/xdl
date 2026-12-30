import chisel3._
import chisel3.util.{Cat, ShiftRegister}

class Trial(width: Int, extra: Int, tagMsb: Boolean) extends RawModule {
  require(width > 0, "width must be positive")
  require(extra >= 0, "extra must be nonnegative")

  val clk   = IO(Input(Clock()))
  val rst   = IO(Input(Bool()))
  val flush = IO(Input(Bool()))
  val en    = IO(Input(Bool()))
  val valid = IO(Input(Bool()))
  val data  = IO(Input(UInt(width.W)))
  val frame = IO(Output(UInt((width + 1).W)))

  withClockAndReset(clk, rst || flush) {
    val word = if (tagMsb) Cat(valid, data) else Cat(data, valid)
    frame := ShiftRegister(word, 1 + extra, 0.U(word.getWidth.W), en)
  }
}
