-- The sink must see 1, 2, 3, ... in order: the first mismatch is the failure.
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.env.finish;

entity tb is
end entity;

architecture sim of tb is
    signal clk : std_logic := '0';
    signal rst : std_logic := '1';
    signal data : std_logic_vector(7 downto 0);
    signal valid : std_logic;
    signal done : boolean := false;
begin
    clk <= not clk after 5 ns when not done;
    dut : entity work.top port map (clk => clk, rst => rst, data => data, valid => valid);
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

    check : process (clk)
        variable expected : unsigned(7 downto 0) := to_unsigned(1, 8);
    begin
        if rising_edge(clk) and rst = '0' and not done then
            if valid = '1' and << signal .tb.dut.out_ready : std_logic >> = '1' then
                if unsigned(data) /= expected then
                    report "FAIL time=" & integer'image(now / 1 ps) & " signal=top.data expected="
                        & integer'image(to_integer(expected)) & " got="
                        & integer'image(to_integer(unsigned(data)));
                    finish;
                end if;
                expected := expected + 1;
            end if;
        end if;
    end process;
end architecture;
