import spinal.core._
import spinal.lib.BufferCC

class ToggleBridge extends Component {
  val clk_src, clk_dst, rst_n, vi, ro = in Bool()
  val ri, vo = out Bool()

  val async = ClockDomainConfig(resetKind = ASYNC, resetActiveLevel = LOW)
  val srcUp, dstUp, request, ack = Bool()

  val src = new ClockingArea(ClockDomain(clk_src, rst_n, config = async)) {
    srcUp := BufferCC(True, False, 2)
    val running = new ClockEnableArea(srcUp) {
      val peerUp = BufferCC(dstUp, False, 2)
      val returned = BufferCC(ack, False, 2)
      val sent = Reg(Bool()) init False
      ri := peerUp && sent === returned
      when(vi && ri) { sent := !sent }
      request := sent
    }
  }

  val dst = new ClockingArea(ClockDomain(clk_dst, rst_n, config = async)) {
    dstUp := BufferCC(True, False, 2)
    val running = new ClockEnableArea(dstUp) {
      val peerUp = BufferCC(srcUp, False, 2)
      val pending = BufferCC(request, False, 2)
      val received = Reg(Bool()) init False
      vo := peerUp && pending =/= received
      when(ro && vo) { received := pending }
      ack := received
    }
  }
}
