import spinal.core._

class Trial(w: Int, monitor: Boolean) extends Component {
  val clk, rst, clear, valid, ready, bad = in Bool()
  val data = in Bits(w bits)
  val frame = out Bits(w + 1 bits)
  val taken, pulse = out Bool()
  val alarm = out Bits(w + 1 bits)

  val sync = ClockDomain(clk, rst, config = ClockDomainConfig(resetKind = SYNC))
  val status = new ClockingArea(sync) {
    // BEGIN status
    val seen = Reg(Bool()) init False
    val fire = valid && ready
    val hit = if (monitor) fire && bad else False
    seen := fire
    taken := seen
    pulse := hit
    alarm := 0
    // END status
  }
  frame := valid ## data
}
