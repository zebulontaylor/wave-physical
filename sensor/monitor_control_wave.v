module monitor_control_wave(
    input clk, rst, recalibrate, clk_locked, drained,
    output [1:0] clk_code,
    output clk_req, run, fault
);
    wire probe;
    wire [1:0] taps;
    wave_clock control (.ref_clk(clk), .rst(rst), .recalibrate(recalibrate),
                        .clk_locked(clk_locked), .drained(drained), .taps(taps), .probe(probe),
                        .clk_code(clk_code), .clk_req(clk_req), .run(run), .fault(fault));
    delay_sensor_wave sensor (.clk(clk), .probe(probe), .taps(taps));
endmodule
