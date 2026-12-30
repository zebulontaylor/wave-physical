// Keep code fixed while clk runs. Stop clk low and let all taps settle
// before selecting a different delay.
module wave_strobe (
    input clk,
    input [2:0] code,
    output launch_clk,
    output capture_clk
);
    wire [3:0] reference;
    wire [7:1] tap;
    wire [3:0] pair;
    wire [1:0] group;
    wire selected;

    // Match the delay of the selection tree on the launch branch.
    sky130_fd_sc_hd__clkbuf_1 ref0 (.A(clk), .X(reference[0]));
    sky130_fd_sc_hd__clkbuf_1 ref1 (.A(reference[0]), .X(reference[1]));
    sky130_fd_sc_hd__clkbuf_1 ref2 (.A(reference[1]), .X(reference[2]));
    sky130_fd_sc_hd__clkbuf_1 ref3 (.A(reference[2]), .X(reference[3]));
    sky130_fd_sc_hd__clkbuf_4 launch (.A(reference[3]), .X(launch_clk));

    sky130_fd_sc_hd__clkbuf_1 delay1 (.A(clk), .X(tap[1]));
    sky130_fd_sc_hd__clkbuf_1 delay2 (.A(tap[1]), .X(tap[2]));
    sky130_fd_sc_hd__clkbuf_1 delay3 (.A(tap[2]), .X(tap[3]));
    sky130_fd_sc_hd__clkbuf_1 delay4 (.A(tap[3]), .X(tap[4]));
    sky130_fd_sc_hd__clkbuf_1 delay5 (.A(tap[4]), .X(tap[5]));
    sky130_fd_sc_hd__clkbuf_1 delay6 (.A(tap[5]), .X(tap[6]));
    sky130_fd_sc_hd__clkbuf_1 delay7 (.A(tap[6]), .X(tap[7]));

    sky130_fd_sc_hd__mux2i_1 mux0 (.A0(clk), .A1(tap[1]), .S(code[0]), .Y(pair[0]));
    sky130_fd_sc_hd__mux2i_1 mux1 (.A0(tap[2]), .A1(tap[3]), .S(code[0]), .Y(pair[1]));
    sky130_fd_sc_hd__mux2i_1 mux2 (.A0(tap[4]), .A1(tap[5]), .S(code[0]), .Y(pair[2]));
    sky130_fd_sc_hd__mux2i_1 mux3 (.A0(tap[6]), .A1(tap[7]), .S(code[0]), .Y(pair[3]));
    sky130_fd_sc_hd__mux2i_1 mux4 (.A0(pair[0]), .A1(pair[1]), .S(code[1]), .Y(group[0]));
    sky130_fd_sc_hd__mux2i_1 mux5 (.A0(pair[2]), .A1(pair[3]), .S(code[1]), .Y(group[1]));
    sky130_fd_sc_hd__mux2_1 mux6 (.A0(group[0]), .A1(group[1]), .S(code[2]), .X(selected));
    sky130_fd_sc_hd__clkbuf_4 capture (.A(selected), .X(capture_clk));
endmodule
