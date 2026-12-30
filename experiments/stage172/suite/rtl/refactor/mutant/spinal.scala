import spinal.core._

class Trial(w: Int, down: Boolean) extends Component {
  val clk, rst, capture = in Bool()
  val start_tick, end_tick = in UInt(w bits)
  val stamp = out Bits(w + 1 bits)

  val domain = ClockDomain(clk, rst, config = ClockDomainConfig(resetKind = SYNC))
  val timer = new ClockingArea(domain) {
    // BEGIN timer
    val a = start_tick
    val b = end_tick
    val elapsed = if (down) (!(b < a)) ## (a - b) else (b < a) ## (b - a)
    stamp := RegNextWhen(elapsed, capture) init 0
    // END timer
  }
}
