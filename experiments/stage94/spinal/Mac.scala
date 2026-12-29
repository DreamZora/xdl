import spinal.core._

class Mac(w: Int, shift: Int, latency: Int) extends SingleClock {
  val en, vi = in Bool()
  val xa, xb = in Bits(w bits)
  val bias = in Bits(2*w + 1 bits)
  val vo = out Bool()
  val dout = out Bits(w + 2 bits)

  val pipe = new ClockingArea(sync) {
    val sum = (xa.asSInt * xb.asSInt) +^ bias.asSInt
    val scaled = (sum >> shift).resize(w + 2)
    val result = (0 until latency).foldLeft(vi ## scaled.asBits) { (data, _) =>
      RegNextWhen(data, en) init 0
    }
    vo := result.msb
    dout := result(w+1 downto 0)
  }
}
