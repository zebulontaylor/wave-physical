module pvt_sensor_wave(input clk, input probe, output [3:0] taps);
    wire [58:0] line;
    sky130_fd_sc_hd__dfxtp_1 launch (.CLK(clk), .D(probe), .Q(line[0]));

    // The mix of gate and metal delays separates fast low-voltage and
    // typical probes with nearly equal transit in a dlygate4sd3 chain.
    sky130_fd_sc_hd__dlygate4sd1_1 d01 (.A(line[0]), .X(line[1]));
    sky130_fd_sc_hd__dlygate4sd1_1 d02 (.A(line[1]), .X(line[2]));
    sky130_fd_sc_hd__dlygate4sd1_1 d03 (.A(line[2]), .X(line[3]));
    sky130_fd_sc_hd__dlygate4sd1_1 d04 (.A(line[3]), .X(line[4]));
    sky130_fd_sc_hd__dlygate4sd1_1 d05 (.A(line[4]), .X(line[5]));
    sky130_fd_sc_hd__dlygate4sd1_1 d06 (.A(line[5]), .X(line[6]));
    sky130_fd_sc_hd__dlygate4sd1_1 d07 (.A(line[6]), .X(line[7]));
    sky130_fd_sc_hd__dlygate4sd1_1 d08 (.A(line[7]), .X(line[8]));
    sky130_fd_sc_hd__dlygate4sd1_1 d09 (.A(line[8]), .X(line[9]));
    sky130_fd_sc_hd__dlygate4sd1_1 d10 (.A(line[9]), .X(line[10]));
    sky130_fd_sc_hd__dlygate4sd1_1 d11 (.A(line[10]), .X(line[11]));
    sky130_fd_sc_hd__dlygate4sd1_1 d12 (.A(line[11]), .X(line[12]));
    sky130_fd_sc_hd__dlygate4sd1_1 d13 (.A(line[12]), .X(line[13]));
    sky130_fd_sc_hd__dlygate4sd1_1 d14 (.A(line[13]), .X(line[14]));
    sky130_fd_sc_hd__dlygate4sd1_1 d15 (.A(line[14]), .X(line[15]));
    sky130_fd_sc_hd__dlygate4sd3_1 d16 (.A(line[15]), .X(line[16]));
    sky130_fd_sc_hd__dlymetal6s6s_1 d17 (.A(line[16]), .X(line[17]));
    sky130_fd_sc_hd__dlymetal6s6s_1 d18 (.A(line[17]), .X(line[18]));
    sky130_fd_sc_hd__dlymetal6s6s_1 d19 (.A(line[18]), .X(line[19]));
    sky130_fd_sc_hd__dlymetal6s6s_1 d20 (.A(line[19]), .X(line[20]));
    sky130_fd_sc_hd__dlymetal6s6s_1 d21 (.A(line[20]), .X(line[21]));
    sky130_fd_sc_hd__inv_1 inv0 (.A(line[21]), .Y(line[22]));
    sky130_fd_sc_hd__dlygate4sd1_1 d22 (.A(line[22]), .X(line[23]));
    sky130_fd_sc_hd__dlygate4sd1_1 d23 (.A(line[23]), .X(line[24]));
    sky130_fd_sc_hd__dlygate4sd1_1 d24 (.A(line[24]), .X(line[25]));
    sky130_fd_sc_hd__dlygate4sd1_1 d25 (.A(line[25]), .X(line[26]));
    sky130_fd_sc_hd__dlygate4sd1_1 d26 (.A(line[26]), .X(line[27]));
    sky130_fd_sc_hd__dlygate4sd1_1 d27 (.A(line[27]), .X(line[28]));
    sky130_fd_sc_hd__dlygate4sd1_1 d28 (.A(line[28]), .X(line[29]));
    sky130_fd_sc_hd__dlygate4sd1_1 d29 (.A(line[29]), .X(line[30]));
    sky130_fd_sc_hd__dlygate4sd1_1 d30 (.A(line[30]), .X(line[31]));
    sky130_fd_sc_hd__dlygate4sd1_1 d31 (.A(line[31]), .X(line[32]));
    sky130_fd_sc_hd__dlygate4sd1_1 d32 (.A(line[32]), .X(line[33]));
    sky130_fd_sc_hd__dlygate4sd1_1 d33 (.A(line[33]), .X(line[34]));
    sky130_fd_sc_hd__dlygate4sd1_1 d34 (.A(line[34]), .X(line[35]));
    sky130_fd_sc_hd__dlygate4sd1_1 d35 (.A(line[35]), .X(line[36]));
    sky130_fd_sc_hd__dlygate4sd1_1 d36 (.A(line[36]), .X(line[37]));
    sky130_fd_sc_hd__dlygate4sd3_1 d37 (.A(line[37]), .X(line[38]));
    sky130_fd_sc_hd__dlymetal6s6s_1 d38 (.A(line[38]), .X(line[39]));
    sky130_fd_sc_hd__dlymetal6s6s_1 d39 (.A(line[39]), .X(line[40]));
    sky130_fd_sc_hd__dlymetal6s6s_1 d40 (.A(line[40]), .X(line[41]));
    sky130_fd_sc_hd__dlymetal6s6s_1 d41 (.A(line[41]), .X(line[42]));
    sky130_fd_sc_hd__dlymetal6s6s_1 d42 (.A(line[42]), .X(line[43]));
    sky130_fd_sc_hd__inv_1 inv1 (.A(line[43]), .Y(line[44]));
    sky130_fd_sc_hd__dfxtp_1 sample0 (.CLK(clk), .D(line[44]), .Q(taps[0]));

    sky130_fd_sc_hd__dlygate4sd3_1 d43 (.A(line[44]), .X(line[45]));
    sky130_fd_sc_hd__inv_1 inv2 (.A(line[45]), .Y(line[46]));
    sky130_fd_sc_hd__dlygate4sd3_1 d44 (.A(line[46]), .X(line[47]));
    sky130_fd_sc_hd__inv_1 inv3 (.A(line[47]), .Y(line[48]));
    sky130_fd_sc_hd__dfxtp_1 sample1 (.CLK(clk), .D(line[48]), .Q(taps[1]));

    sky130_fd_sc_hd__dlygate4sd1_1 d45 (.A(line[48]), .X(line[49]));
    sky130_fd_sc_hd__dlymetal6s6s_1 d46 (.A(line[49]), .X(line[50]));
    sky130_fd_sc_hd__inv_1 inv4 (.A(line[50]), .Y(line[51]));
    sky130_fd_sc_hd__dlygate4sd1_1 d47 (.A(line[51]), .X(line[52]));
    sky130_fd_sc_hd__dlymetal6s6s_1 d48 (.A(line[52]), .X(line[53]));
    sky130_fd_sc_hd__inv_1 inv5 (.A(line[53]), .Y(line[54]));
    sky130_fd_sc_hd__dfxtp_1 sample2 (.CLK(clk), .D(line[54]), .Q(taps[2]));

    sky130_fd_sc_hd__dlygate4sd3_1 d49 (.A(line[54]), .X(line[55]));
    sky130_fd_sc_hd__inv_1 inv6 (.A(line[55]), .Y(line[56]));
    sky130_fd_sc_hd__dlygate4sd3_1 d50 (.A(line[56]), .X(line[57]));
    sky130_fd_sc_hd__inv_1 inv7 (.A(line[57]), .Y(line[58]));
    sky130_fd_sc_hd__dfxtp_1 sample3 (.CLK(clk), .D(line[58]), .Q(taps[3]));
endmodule
