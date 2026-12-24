#!/bin/sh
# Starts the made-up house for real, plays with it for two minutes, and stops it.
set -eu
cd "$(dirname "$0")/.."
house=./made-up-house
$house help > /dev/null
out=.made-up-house/run.txt
$house start --new > "$out" 2>&1 &
running=$!
trap '$house stop > /dev/null 2>&1 || true; wait $running || true' EXIT

seconds=0
until grep -q Ready "$out"; do
  seconds=$((seconds + 1))
  if [ $seconds -gt 400 ] || ! kill -0 $running 2> /dev/null; then
    cat "$out" .made-up-house/home-assistant.log
    exit 1
  fi
  sleep 1
done
echo "ok     started in $seconds seconds"

expect() {
  want=$1
  shift
  got=$($house "$@" || true)
  case "$got" in
    *"$want"*) echo "ok     $*: $want" ;;
    *) echo "WRONG  $*: expected \"$want\", got: $got"; exit 1 ;;
  esac
}
wait_for() {
  want=$1
  tries=0
  until $house look | grep -q "$want"; do
    tries=$((tries + 1))
    if [ $tries -gt 80 ]; then
      echo "WRONG  never saw: $want"
      $house look
      exit 1
    fi
    sleep 1
  done
  echo "ok     saw: $want"
}

wait_for "Line open"
expect Done leak kitchen_leak
wait_for "1 water alerts"
expect Done dry kitchen_leak
expect Done open water
expect "taken, done" press close_water water
expect "taken, done" press light porch on
expect old press light porch off age=31
expect not_ticked press light garden off
expect limits press thermostat hallway 90
expect "taken, done" press thermostat hallway 74
expect "Handed over" again
wait_for "refused number"
expect "is off" internet off
expect Done open garage
wait_for "Line closed"
expect "No command was made" press light porch off
expect "power is back" power-cut 1
expect "is on" internet on
wait_for "Line open"
wait_for "Garage door: position=open"
expect "taken, done" press light porch off
expect Ended end
wait_for "Ended: asked"
echo "Everything as it should be"
