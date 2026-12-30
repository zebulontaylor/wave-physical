`timescale 1fs/1fs

module replay_tb;
    localparam int Period = 64000;
    localparam logic [0:5] Words = 6'b101101;

    logic pulse_in, delay_in;
    wire pulse_d, tap1, tap2, delay_d;
    int pulse_fd, delay_fd;

    // The 1 ps pulse must cancel the pending rise before it reaches pulse_d.
    assign #2000 pulse_d = pulse_in;

    // Each stage passes a full-period word. The whole path takes 135 ps.
    assign #45000 tap1 = delay_in;
    assign #45000 tap2 = tap1;
    assign #45000 delay_d = tap2;

    always @(pulse_d)
        if ($time > 0) $fdisplay(pulse_fd, "D %0d %b", $time, pulse_d);
    always @(delay_d)
        if ($time > 0) $fdisplay(delay_fd, "D %0d %b", $time, delay_d);

    task automatic capture(input int fd, input int id, input logic expected, actual);
        $fdisplay(fd, "C %0d %0d %b", $time, id, expected);
        if (actual !== expected)
            $fatal(1, "At %0d fs launch %0d expected %b got %b", $time, id, expected, actual);
    endtask

    initial begin
        pulse_fd = $fopen("pulse_events.log", "w");
        delay_fd = $fopen("delay_events.log", "w");
        if (!pulse_fd || !delay_fd) $fatal(1, "Cannot open event logs");
        pulse_in = 0;
        delay_in = 0;
        fork
            begin
                #65000 pulse_in = 1;
                #1000  pulse_in = 0;
                #2000  pulse_in = 1;
            end
            begin
                #Period capture(pulse_fd, 0, 0, pulse_d);
                #Period capture(pulse_fd, 1, 1, pulse_d);
                #(Period/2);
                $fdisplay(pulse_fd, "E %0d", $time);
                $fclose(pulse_fd);
            end
            begin
                #(3*Period);
                for (int i = 0; i <= $high(Words); i++) begin
                    delay_in = Words[i];
                    #Period;
                end
            end
            begin
                #(5*Period + Period/4);
                for (int i = 0; i <= $high(Words); i++) begin
                    capture(delay_fd, i, Words[i], delay_d);
                    if (i < $high(Words)) #Period;
                end
                #(Period/2);
                $fdisplay(delay_fd, "E %0d", $time);
                $fclose(delay_fd);
            end
        join
        $display("PASS replay_tb");
        $finish;
    end
endmodule
