import chisel3._
import chisel3.util.{Cat, ShiftRegister}

class Mac(width: Int, shift: Int, stages: Int) extends ClockedTrial {
  val en = IO(Input(Bool()))
  val vi = IO(Input(Bool()))
  val xa = IO(Input(UInt(width.W)))
  val xb = IO(Input(UInt(width.W)))
  val bias = IO(Input(UInt((2 * width + 1).W)))
  val vo = IO(Output(Bool()))
  val dout = IO(Output(UInt((width + 2).W)))

  withClockAndReset(clk, rst) {
    val sum = (xa.asSInt * xb.asSInt) +& bias.asSInt
    val result = (sum >> shift).asUInt(width + 1, 0)
    val pipe = ShiftRegister(Cat(vi, result), stages, 0.U((width + 3).W), en)
    vo := pipe(width + 2)
    dout := pipe(width + 1, 0)
  }
}
