import spinal.core._

class Trial(w: Int, t: Int, firstHigh: Boolean) extends Component {
  val first, second = in Bits(w bits)
  val tag = out Bits(t bits)
  val addr = out Bits(w bits)
  val count = out Bits(w - t bits)
  val descriptor = if (firstHigh) first ## second else second ## first

  // BEGIN fields
  tag := descriptor(t - 1 downto 0)
  addr := descriptor(w + t - 1 downto t)
  count := descriptor(2 * w - 1 downto w + t)
  // END fields
}
