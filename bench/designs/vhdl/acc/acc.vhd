-- An accumulator behind a ready/valid input: sums items, emits the sum on in_last.
-- The VHDL twin of designs/sv/acc.
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity acc is
    generic (W : positive := 8);
    port (
        clk       : in  std_logic;
        rst       : in  std_logic;
        in_valid  : in  std_logic;
        in_ready  : out std_logic;
        in_data   : in  std_logic_vector(W - 1 downto 0);
        in_last   : in  std_logic;
        out_valid : out std_logic;
        out_ready : in  std_logic;
        out_data  : out std_logic_vector(W - 1 downto 0));
end entity;

architecture rtl of acc is
    type state_t is (IDLE, SUM, EMIT);
    signal state_q : state_t;
    signal acc_q   : unsigned(W - 1 downto 0);
begin
    in_ready <= '0' when state_q = EMIT else '1';
    out_valid <= '1' when state_q = EMIT else '0';
    out_data <= std_logic_vector(acc_q);

    process (clk)
    begin
        if rising_edge(clk) then
            if rst = '1' then
                state_q <= IDLE;
                acc_q <= (others => '0');
            else
                case state_q is
                    when IDLE | SUM =>
                        if in_valid = '1' then
                            if state_q = IDLE then
                                acc_q <= unsigned(in_data);
                            else
                                acc_q <= acc_q + unsigned(in_data);
                            end if;
                            if in_last = '1' then
                                state_q <= EMIT;
                            else
                                state_q <= SUM;
                            end if;
                        end if;
                    when EMIT =>
                        if out_ready = '1' then
                            state_q <= IDLE;
                        end if;
                end case;
            end if;
        end if;
    end process;
end architecture;
