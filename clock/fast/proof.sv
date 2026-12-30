module check_bridge(input logic tile_clk, rst, run);
    wire launch_enable, drained, read_valid;
    wire old_launch, old_drained;
    bridge_fast_wave dut (.*);
    wave_clock_bridge reference (.tile_clk, .rst, .run,
        .launch_enable(old_launch), .drained(old_drained));

    logic [2:0] launches;
    logic active = 0;
    always_ff @(posedge tile_clk) begin
        if (rst) begin
            launches <= '0;
            active <= 1;
        end else launches <= {launches[1:0], old_launch};
    end

    always_comb begin
        if (active) begin
            assert (launch_enable == old_launch);
            assert (drained == old_drained);
            assert (read_valid == launches[2]);
            assert (drained == (launches == 0));
        end
    end
endmodule
