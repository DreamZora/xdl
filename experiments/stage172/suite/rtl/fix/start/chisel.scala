import chisel3._
import chisel3.util.Cat

class Trial(w: Int, t: Int, firstHigh: Boolean) extends RawModule {
  val first = IO(Input(UInt(w.W)))
  val second = IO(Input(UInt(w.W)))
  val tag = IO(Output(UInt(t.W)))
  val addr = IO(Output(UInt(w.W)))
  val count = IO(Output(UInt((w - t).W)))
  val descriptor = if (firstHigh) Cat(first, second) else Cat(second, first)

  // BEGIN fields
  tag := descriptor(t - 1, 0)
  addr := descriptor(w + t - 1, t)
  count := descriptor(2 * w - 1, w + t)
  // END fields
}
