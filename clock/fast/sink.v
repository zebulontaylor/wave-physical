module sink(clk, d, q);
input clk, d;
output q;
sky130_fd_sc_hd__dfxtp_1 receiver (.D(d), .CLK(clk), .Q(q));
endmodule
