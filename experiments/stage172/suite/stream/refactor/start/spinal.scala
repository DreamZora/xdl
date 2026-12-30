import spinal.core._

class Trial(width: Int) extends Component {
  val clk, rst = in Bool()
  val s_valid, s_dst, s_last = in Bool()
  val s_data = in UInt(width bits)
  val s_ready = out Bool()
  val a_ready, b_ready = in Bool()
  val a_valid, a_last, b_valid, b_last = out Bool()
  val a_data, b_data = out UInt(width bits)

  val sync = ClockDomain(clk, rst, config = ClockDomainConfig(resetKind = SYNC))
  val fifo = new ClockingArea(sync) {
    val head_valid = Reg(Bool()) init False
    val tail_valid = Reg(Bool()) init False
    val head_dst = Reg(Bool()) init False
    val tail_dst = Reg(Bool()) init False
    val head_last = Reg(Bool()) init False
    val tail_last = Reg(Bool()) init False
    // BEGIN storage
    val head_a = Reg(UInt(width bits)) init 0
    val head_b = Reg(UInt(width bits)) init 0
    val tail_a = Reg(UInt(width bits)) init 0
    val tail_b = Reg(UInt(width bits)) init 0
    // END storage

    val show_a = head_valid && !head_dst
    val show_b = head_valid && head_dst
    val pop = (show_a && a_ready) || (show_b && b_ready)
    val push = s_valid && !tail_valid
    val advance = pop && tail_valid
    val to_head = push && (!head_valid || pop)
    val to_tail = push && head_valid && !pop
    head_valid := (head_valid && !pop) || advance || to_head
    tail_valid := (tail_valid && !pop) || to_tail
    when(advance) {
      head_dst := tail_dst
      head_last := tail_last
    } elsewhen(to_head) {
      head_dst := s_dst
      head_last := s_last
    }
    when(to_tail) {
      tail_dst := s_dst
      tail_last := s_last
    }

    s_ready := !tail_valid
    a_valid := show_a
    b_valid := show_b
    a_last := show_a && head_last
    b_last := show_b && head_last
    // BEGIN payload
    val word_a = Mux(s_dst, U(0, width bits), s_data)
    val word_b = Mux(s_dst, s_data, U(0, width bits))
    when(advance) {
      head_a := tail_a
      head_b := tail_b
    } elsewhen(to_head) {
      head_a := word_a
      head_b := word_b
    }
    when(to_tail) {
      tail_a := word_a
      tail_b := word_b
    }
    a_data := Mux(head_valid, head_a, U(0, width bits))
    b_data := Mux(head_valid, head_b, U(0, width bits))
    // END payload
  }
}
