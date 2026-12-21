library ieee;
use ieee.std_logic_1164.all;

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
        for i in 1 to 60 loop
            wait until rising_edge(clk);
        end loop;
        done <= true;
        wait;
    end process;
end architecture;
