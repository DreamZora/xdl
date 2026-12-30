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
  tag := descriptor(2 * w - 1, 2 * w - t)
  addr := descriptor(2 * w - t - 1, w - t)
  count := descriptor(w - t - 1, 0)
  // END fields
}
