#!/bin/bash
# camp.sh <first global index> <local workers> <global workers> <episodes> <out> <list> [gazebo]
mkdir -p $5
for i in $(seq 0 $(($2-1))); do bash /content/iort/v2/worker.sh $i $(($1+i)) $3 $4 $5 $6 $7 & done; wait
