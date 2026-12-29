object Bench {
  def main(args: Array[String]): Unit = {
    scala.io.Source.stdin.getLines().foreach { request =>
      val Array(w, s, l) = request.split(" ").map(_.toInt)
      val config = SpinalConfig(targetDirectory = ".", netlistFileName = "mac.sv",
                                headerWithRepoHash = false)
      config.generateSystemVerilog {
        val dut = new Mac(w, s, l)
        dut.setDefinitionName("Trial")
        dut
      }
      println("READY")
    }
  }
}
