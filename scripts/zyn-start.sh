#!/bin/bash
zynaddsubfx -U -I jack -O jack -b 128 2>&1 | while IFS= read -r line; do
    if [[ "$line" =~ lo\ server\ running\ on\ ([0-9]+) ]]; then
        echo "${BASH_REMATCH[1]}" > /tmp/zyn-osc-port
    fi
done
