import spinal.core._

class Trial(w: Int, down: Boolean) extends Component {
  val clk, rst, capture = in Bool()
  val start_tick, end_tick = in UInt(w bits)
  val stamp = out Bits(w + 1 bits)

  val domain = ClockDomain(clk, rst, config = ClockDomainConfig(resetKind = SYNC))
  val timer = new ClockingArea(domain) {
    // BEGIN timer
    val lhs = if (down) start_tick else end_tick
    val rhs = if (down) end_tick else start_tick
    val delta = lhs.resize(w + 1) - rhs.resize(w + 1)
    val saved = RegNextWhen(delta, capture) init 0
    stamp := saved.asBits
    // END timer
  }
}
