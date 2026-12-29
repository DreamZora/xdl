import spinal.core._

object Generate {
  def main(args: Array[String]): Unit = {
    SpinalConfig(targetDirectory = args(0)).generateSystemVerilog(new Trial)
  }
}
