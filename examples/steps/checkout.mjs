// No dependency. Works with or without TraceDiff; keep logs off stdout.
import { appendFileSync } from 'node:fs'

const start = process.hrtime.bigint()
const us = () => Number((process.hrtime.bigint() - start) / 1000n)
const log = process.env.TRACEDIFF_STEPS
const io = process.env.TRACEDIFF_STEP_IO === '1'

// For simple synchronous calls. Use a unique node ID for each logical step.
function step(node_id, input, calculate, parent_id = 'process') {
  if (!log) return calculate(input)
  const start_us = us()
  let output,
    status = 'error'
  try {
    output = calculate(input)
    status = 'ok'
    return output
  } finally {
    const event = { node_id, parent_id, start_us, duration_us: us() - start_us, status }
    if (io) Object.assign(event, { input, output })
    appendFileSync(log, JSON.stringify(event) + '\n')
  }
}

// The candidate incorrectly charges shipping on an order of exactly ¥100.
const candidate = process.argv[2] === 'candidate'
const amount = 10000
const fee = step('shipping', { amount }, (x) => {
  const free = candidate ? x.amount > 10000 : x.amount >= 10000
  return { fee_cents: free ? 0 : 600 }
})
const result = step(
  'invoice',
  { amount, ...fee },
  (x) => ({
    total_cents: x.amount + x.fee_cents,
  }),
  'shipping',
)
console.log(JSON.stringify(result))
