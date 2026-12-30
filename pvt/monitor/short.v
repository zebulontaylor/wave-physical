module pvt_sensor_wave(input clk, input probe, output [3:0] taps);
    wire [35:0] line;
    sky130_fd_sc_hd__dfxtp_1 launch (.CLK(clk), .D(probe), .Q(line[0]));

    // Each tap sees the launch polarity. Inverting partway through each
    // segment puts both rising and falling delay arcs on the same path.
    sky130_fd_sc_hd__dlygate4sd3_1 d01 (.A(line[0]), .X(line[1]));
    sky130_fd_sc_hd__dlygate4sd3_1 d02 (.A(line[1]), .X(line[2]));
    sky130_fd_sc_hd__dlygate4sd3_1 d03 (.A(line[2]), .X(line[3]));
    sky130_fd_sc_hd__dlygate4sd3_1 d04 (.A(line[3]), .X(line[4]));
    sky130_fd_sc_hd__dlygate4sd3_1 d05 (.A(line[4]), .X(line[5]));
    sky130_fd_sc_hd__dlygate4sd3_1 d06 (.A(line[5]), .X(line[6]));
    sky130_fd_sc_hd__inv_1 inv0 (.A(line[6]), .Y(line[7]));
    sky130_fd_sc_hd__dlygate4sd3_1 d07 (.A(line[7]), .X(line[8]));
    sky130_fd_sc_hd__dlygate4sd3_1 d08 (.A(line[8]), .X(line[9]));
    sky130_fd_sc_hd__dlygate4sd3_1 d09 (.A(line[9]), .X(line[10]));
    sky130_fd_sc_hd__dlygate4sd3_1 d10 (.A(line[10]), .X(line[11]));
    sky130_fd_sc_hd__dlygate4sd3_1 d11 (.A(line[11]), .X(line[12]));
    sky130_fd_sc_hd__dlygate4sd3_1 d12 (.A(line[12]), .X(line[13]));
    sky130_fd_sc_hd__dlygate4sd3_1 d13 (.A(line[13]), .X(line[14]));
    sky130_fd_sc_hd__inv_1 inv1 (.A(line[14]), .Y(line[15]));
    sky130_fd_sc_hd__dfxtp_1 sample0 (.CLK(clk), .D(line[15]), .Q(taps[0]));

    sky130_fd_sc_hd__dlygate4sd3_1 d14 (.A(line[15]), .X(line[16]));
    sky130_fd_sc_hd__inv_1 inv2 (.A(line[16]), .Y(line[17]));
    sky130_fd_sc_hd__dlygate4sd3_1 d15 (.A(line[17]), .X(line[18]));
    sky130_fd_sc_hd__dlygate4sd3_1 d16 (.A(line[18]), .X(line[19]));
    sky130_fd_sc_hd__inv_1 inv3 (.A(line[19]), .Y(line[20]));
    sky130_fd_sc_hd__dfxtp_1 sample1 (.CLK(clk), .D(line[20]), .Q(taps[1]));

    sky130_fd_sc_hd__dlygate4sd3_1 d17 (.A(line[20]), .X(line[21]));
    sky130_fd_sc_hd__inv_1 inv4 (.A(line[21]), .Y(line[22]));
    sky130_fd_sc_hd__dlygate4sd3_1 d18 (.A(line[22]), .X(line[23]));
    sky130_fd_sc_hd__inv_1 inv5 (.A(line[23]), .Y(line[24]));
    // Two more pairs move sample2 away from a reference edge in SS.
    sky130_fd_sc_hd__inv_1 inv6 (.A(line[24]), .Y(line[25]));
    sky130_fd_sc_hd__inv_1 inv7 (.A(line[25]), .Y(line[26]));
    sky130_fd_sc_hd__inv_1 inv8 (.A(line[26]), .Y(line[27]));
    sky130_fd_sc_hd__inv_1 inv9 (.A(line[27]), .Y(line[28]));
    sky130_fd_sc_hd__dfxtp_1 sample2 (.CLK(clk), .D(line[28]), .Q(taps[2]));

    // The shorter final segment separates the two slow-corner readings
    // at 1.40 V, 100 C and 1.44 V, -40 C.
    sky130_fd_sc_hd__dlymetal6s6s_1 d19 (.A(line[28]), .X(line[29]));
    sky130_fd_sc_hd__dlymetal6s4s_1 d20 (.A(line[29]), .X(line[30]));
    sky130_fd_sc_hd__inv_1 inv10 (.A(line[30]), .Y(line[31]));
    sky130_fd_sc_hd__dlygate4sd3_1 d21 (.A(line[31]), .X(line[32]));
    sky130_fd_sc_hd__dlygate4sd3_1 d22 (.A(line[32]), .X(line[33]));
    sky130_fd_sc_hd__dlygate4sd3_1 d23 (.A(line[33]), .X(line[34]));
    sky130_fd_sc_hd__inv_1 inv11 (.A(line[34]), .Y(line[35]));
    sky130_fd_sc_hd__dfxtp_1 sample3 (.CLK(clk), .D(line[35]), .Q(taps[3]));
endmodule
