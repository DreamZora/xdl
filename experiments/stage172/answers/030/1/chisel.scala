import chisel3._
import chisel3.util.Cat

class Trial(w: Int, monitor: Boolean) extends RawModule {
  val clk = IO(Input(Clock()))
  val rst = IO(Input(Bool()))
  val clear = IO(Input(Bool()))
  val valid = IO(Input(Bool()))
  val ready = IO(Input(Bool()))
  val bad = IO(Input(Bool()))
  val data = IO(Input(UInt(w.W)))
  val frame = IO(Output(UInt((w + 1).W)))
  val taken = IO(Output(Bool()))
  val pulse = IO(Output(Bool()))
  val alarm = IO(Output(UInt((w + 1).W)))

  withClockAndReset(clk, rst) {
    // BEGIN status
    val seen = RegInit(false.B)
    val fire = valid && ready
    val hit = if (monitor) fire && bad else false.B
    seen := fire
    taken := seen
    pulse := hit
    if (monitor) {
      val record = RegInit(0.U((w + 1).W))
      when (hit && (clear || !record(w))) {
        record := Cat(true.B, data)
      }.elsewhen (clear) {
        record := 0.U
      }
      alarm := record
    } else {
      alarm := 0.U
    }
    // END status
  }
  frame := Cat(valid, data)
}
