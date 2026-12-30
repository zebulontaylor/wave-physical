// Timing wrapper. Each block keeps its extracted clock tree.
module pvt_pair(input ref_clk, rst, recalibrate, clk_locked, drained,
                output [3:0] clk_code, output clk_req, run, fault);
    wire probe;
    wire [3:0] taps;

    pvt_control_wave control (.ref_clk(ref_clk), .rst(rst), .recalibrate(recalibrate),
        .clk_locked(clk_locked), .drained(drained), .probe(probe), .taps(taps),
        .clk_code(clk_code), .clk_req(clk_req), .run(run), .fault(fault));
    pvt_sensor_wave sensor (.clk(ref_clk), .probe(probe), .taps(taps));
endmodule
