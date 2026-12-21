-- The source counts 1, 2, 3, ... in groups of four, so the n-th sum is 16n - 6 (mod 256).
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.env.finish;

entity tb is
end entity;

architecture sim of tb is
    signal clk : std_logic := '0';
    signal rst : std_logic := '1';
    signal sum : std_logic_vector(7 downto 0);
    signal sum_valid : std_logic;
    signal done : boolean := false;
begin
    clk <= not clk after 5 ns when not done;
    dut : entity work.top port map (clk => clk, rst => rst, sum => sum, sum_valid => sum_valid);
    process
    begin
        for i in 1 to 2 loop
            wait until rising_edge(clk);
        end loop;
        rst <= '0';
        for i in 1 to 200 loop
            wait until rising_edge(clk);
        end loop;
        report "PASS";
        done <= true;
        wait;
    end process;

    -- out_ready is '1' when tick_q(1 downto 0) /= "00": the sum is taken on such a cycle
    check : process (clk)
        variable n : natural := 1;
        variable expected : unsigned(7 downto 0);
    begin
        if rising_edge(clk) and rst = '0' and not done then
            if sum_valid = '1' and << signal .tb.dut.out_ready : std_logic >> = '1' then
                expected := to_unsigned((16 * n - 6) mod 256, 8);
                if unsigned(sum) /= expected then
                    report "FAIL time=" & integer'image(now / 1 ps) & " signal=top.sum expected="
                        & integer'image(to_integer(expected)) & " got="
                        & integer'image(to_integer(unsigned(sum)));
                    finish;
                end if;
                n := n + 1;
            end if;
        end if;
    end process;
end architecture;
