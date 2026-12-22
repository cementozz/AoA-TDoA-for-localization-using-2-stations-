"""Independent SF7 test for the published packet. No lora_phy transmitter calls.

Compare with gr-lora_sdr 862746d, lib/{header,add_crc,hamming_enc,
interleaver,gray_demap,modulate}_impl.cc and utilities.h. This is a fixed
profile calculation with zero pad codewords, not a radio measurement.
"""
from binascii import crc_hqx
import numpy as np


def symbols(payload):
    crc = crc_hqx(payload[:-2], 0) ^ int.from_bytes(payload[-2:], 'big')
    state = 255
    data = bytearray()
    for byte in payload:
        data.append(byte ^ state)
        state = (state << 1 & 255) | ((state & 0xb8).bit_count() & 1)
    data.extend(crc.to_bytes(2, 'little'))
    # Length 16, rate index 1 with CRC, 5-bit header checksum 11101.
    header = [1, 0, 3, 1, 13]
    nibbles = [v for byte in data for v in (byte & 15, byte >> 4)] + [0]*6
    blocks = [header] + [nibbles[i:i+7] for i in range(0,42,7)]
    for block in blocks:
        width = len(block)
        masks = [1,2,4,8] + ([7,14,11,13] if width == 5 else [15])
        for column, mask in enumerate(masks):
            gray = 0
            for row in range(width):
                digit = block[(column-row-1) % width]
                gray = gray*2 + ((digit & mask).bit_count() % 2)
            if width == 5:
                gray = gray*4 + 2*(gray.bit_count()%2)
            value = 0
            while gray:
                value ^= gray
                gray >>= 1
            yield (value+1) % 128


def packet(payload):
    t = np.arange(256)/2
    def up(k):
        cycles = t*(t/256 + k/128 - .5) - np.maximum(0,t+k-128)
        return np.exp(2j*np.pi*cycles)
    down = up(0).conj()
    return np.concatenate([up(0)]*8+[up(8),up(16),down,down,down[:64]]+
                          [up(k) for k in symbols(payload)])


def main():
    from digital.phy import receive
    from digital.engine import trusted
    for role, tx in [(1,1),(1,2),(1,3),(2,101)]:
        raw = bytes([1,role,0,tx])+bytes.fromhex('0000002a123456780000007d')
        a = np.pad(packet(raw),(800,1248))
        measured = receive(np.stack([a,a*np.exp(.4j)]).astype('complex64'),42,{tx:role})
        print(measured)
        assert measured['key'].pack() == raw and trusted(measured)
        assert abs(measured['phase']-.4) < .01


if __name__ == '__main__':
    main()
