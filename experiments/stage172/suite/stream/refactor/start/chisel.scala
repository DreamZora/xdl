import chisel3._

class Trial(width: Int) extends RawModule {
  val clk = IO(Input(Clock()))
  val rst = IO(Input(Bool()))
  val s_valid = IO(Input(Bool()))
  val s_ready = IO(Output(Bool()))
  val s_dst = IO(Input(Bool()))
  val s_last = IO(Input(Bool()))
  val s_data = IO(Input(UInt(width.W)))
  val a_valid = IO(Output(Bool()))
  val a_ready = IO(Input(Bool()))
  val a_last = IO(Output(Bool()))
  val a_data = IO(Output(UInt(width.W)))
  val b_valid = IO(Output(Bool()))
  val b_ready = IO(Input(Bool()))
  val b_last = IO(Output(Bool()))
  val b_data = IO(Output(UInt(width.W)))

  withClockAndReset(clk, rst) {
    val head_valid = RegInit(false.B)
    val tail_valid = RegInit(false.B)
    val head_dst = RegInit(false.B)
    val tail_dst = RegInit(false.B)
    val head_last = RegInit(false.B)
    val tail_last = RegInit(false.B)
    // BEGIN storage
    val head_a = RegInit(0.U(width.W))
    val head_b = RegInit(0.U(width.W))
    val tail_a = RegInit(0.U(width.W))
    val tail_b = RegInit(0.U(width.W))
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
    }.elsewhen(to_head) {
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
    val word_a = Mux(s_dst, 0.U, s_data)
    val word_b = Mux(s_dst, s_data, 0.U)
    when(advance) {
      head_a := tail_a
      head_b := tail_b
    }.elsewhen(to_head) {
      head_a := word_a
      head_b := word_b
    }
    when(to_tail) {
      tail_a := word_a
      tail_b := word_b
    }
    a_data := Mux(head_valid, head_a, 0.U)
    b_data := Mux(head_valid, head_b, 0.U)
    // END payload
  }
}
