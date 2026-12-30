import spinal.core._

class Trial(w: Int, swap: Boolean, lockA: Boolean) extends Component {
  val req, bank, admin, peek, has_a, has_b = in Bool()
  val word_a, word_b = in UInt(w bits)
  val deny, retry, take_a, take_b = out Bool()
  val data = out UInt(w bits)

  val is_b = if (swap) !bank else bank
  val available = Mux(is_b, has_b, has_a)

  // BEGIN access
  val limited = if (lockA) !is_b else bank
  // END access
  val blocked = limited && !admin
  val success = req && !blocked && available
  val pop = success && !peek
  deny := req && blocked
  retry := req && !blocked && !available

  // BEGIN delivery
  val front = Mux(is_b, word_b, word_a)
  data := Mux(success, front, U(0, w bits))
  take_a := pop && !is_b
  take_b := pop && is_b
  // END delivery
}
