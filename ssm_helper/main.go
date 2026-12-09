// SPDX-License-Identifier: GPL-3.0-or-later
// Local offline bridge; upstream algorithms remain unchanged.
package main

import (
    "encoding/json"
    "fmt"
    "os"
    "math"
    "github.com/kvarenzn/ssm/scores"
)

type Request struct {
    Chart string `json:"chart"`
    Config *scores.VTEGenerateConfig `json:"config,omitempty"`
}

func main() {
    defer func() { if problem:=recover();problem!=nil { fmt.Fprintln(os.Stderr,"upstream generation failed:",problem);os.Exit(2) } }()
    var request Request
    decoder:=json.NewDecoder(os.Stdin);decoder.DisallowUnknownFields()
    if err:=decoder.Decode(&request);err!=nil { fmt.Fprintln(os.Stderr,err);os.Exit(1) }
    chart,err:=scores.ReadLocalSSMC(request.Chart)
    if err!=nil { fmt.Fprintln(os.Stderr,err);os.Exit(1) }
    config:=request.Config
    if config==nil { config=&scores.VTEGenerateConfig{TapDuration:10,FlickDuration:60,FlickReportInterval:5,FlickFactor:1.0/5,FlickPow:1,SlideReportInterval:10} }
    if config.TapDuration<1 || config.TapDuration>1000 || config.FlickDuration<1 || config.FlickDuration>1000 || config.FlickReportInterval<1 || config.FlickReportInterval>1000 || config.SlideReportInterval<1 || config.SlideReportInterval>1000 || math.IsNaN(config.FlickPow) || math.IsInf(config.FlickPow,0) || config.FlickPow<0.1 || config.FlickPow>8 || math.IsNaN(config.FlickFactor) || math.IsInf(config.FlickFactor,0) || config.FlickFactor<=0 || config.FlickFactor>1 { fmt.Fprintln(os.Stderr,"unsafe generator configuration");os.Exit(1) }
    // GenerateTouchEvent itself invokes NewCloves.Colorize(). It also writes
    // res.json; the Python caller always supplies a private temporary CWD.
    events:=scores.GenerateTouchEvent(config,chart)
    result:=map[string]any{"schema":"ssm-offline-events-v1","upstream_commit":"8682c11e80d58e711332d6f192547fb587438986","config":config,"events":events}
    if err:=json.NewEncoder(os.Stdout).Encode(result);err!=nil { fmt.Fprintln(os.Stderr,err);os.Exit(1) }
}
