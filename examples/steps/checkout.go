// Same contracts as checkout.mjs. Build once before measuring: go build -o bill checkout.go.
package main

import (
	"encoding/json"
	"fmt"
	"os"
	"time"
)

type Fields = map[string]int

var origin = time.Now()

func step(id, parent string, input Fields, fn func(Fields) Fields) Fields {
	start := time.Since(origin).Microseconds()
	output := fn(input)
	end := time.Since(origin).Microseconds()
	if file := os.Getenv("TRACEDIFF_STEPS"); file != "" {
		row := map[string]any{
			"node_id": id, "parent_id": parent,
			"start_us": start, "duration_us": end - start,
		}
		if os.Getenv("TRACEDIFF_STEP_IO") == "1" {
			row["input"], row["output"] = input, output
		}
		log, err := os.OpenFile(file, os.O_APPEND|os.O_WRONLY, 0600)
		if err != nil {
			panic(err)
		}
		defer log.Close()
		if err = json.NewEncoder(log).Encode(row); err != nil {
			panic(err)
		}
	}
	return output
}

func main() {
	candidate := len(os.Args) > 1 && os.Args[1] == "candidate"
	amount := 10000
	fee := step("shipping", "process", Fields{"amount": amount}, func(in Fields) Fields {
		if in["amount"] < 10000 || candidate && in["amount"] == 10000 {
			return Fields{"fee_cents": 600}
		}
		return Fields{"fee_cents": 0}
	})
	result := step("invoice", "shipping", Fields{"amount": amount, "fee_cents": fee["fee_cents"]}, func(in Fields) Fields {
		return Fields{"total_cents": in["amount"] + in["fee_cents"]}
	})
	data, err := json.Marshal(result)
	if err != nil {
		panic(err)
	}
	fmt.Println(string(data))
}
