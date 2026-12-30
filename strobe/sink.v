module sink(input clk, input d, output q);
    sky130_fd_sc_hd__dfxtp_1 receiver (.CLK(clk), .D(d), .Q(q));
endmodule
