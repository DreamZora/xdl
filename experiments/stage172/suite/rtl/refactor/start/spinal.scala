import spinal.core._

class Trial(w: Int, down: Boolean) extends Component {
  val clk, rst, capture = in Bool()
  val start_tick, end_tick = in UInt(w bits)
  val stamp = out Bits(w + 1 bits)

  val domain = ClockDomain(clk, rst, config = ClockDomainConfig(resetKind = SYNC))
  val timer = new ClockingArea(domain) {
    // BEGIN timer
    val a = RegNextWhen(start_tick, capture) init 0
    val b = RegNextWhen(end_tick, capture) init 0
    stamp := (if (down) (a < b) ## (a - b) else (b < a) ## (b - a))
    // END timer
  }
}
