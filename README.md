# blood-compat

Finds out which community projects a new [Blood](https://github.com/anomalyco/blood) release breaks, in the spirit of Rust's [Crater](https://github.com/rust-lang/crater).

It takes the projects listed in [awesome-blood](https://github.com/neiii/awesome-blood), runs `blood check` on each one with several compiler releases, and writes a report. Each day's report is on the [Actions page](https://github.com/yuseferi/blood-compat/actions/workflows/report.yml).

This is an independent community project, not part of Blood.

To see whether a project compiles on a single release, look at [Awesome Blood Verified](https://github.com/AkashPriyadarshii/awesome-blood). This tool compares releases, to show what changed between them.

## Run it

You need Python 3.9 or newer, `git` and `tar`, on macOS arm64 or Linux. There is nothing to install: it downloads the compilers itself and checks their SHA-256.

```sh
python3 compat.py 0.0.21 0.0.22                     # every listed project
python3 compat.py 0.0.21 0.0.22 --only owner/name   # just yours
python3 compat.py 0.0.21 0.0.22 --projects my.txt   # one owner/name per line
```

The report goes to `REPORT.md` and the raw data to `results.json`.

## How to read the report

| Result | Meaning |
|---|---|
| Pass on every version | `blood check` accepted it each time |
| Broke with a newer version | An older release accepted it and the newest one rejects it |
| Need a newer version | The newest release accepts it but an older one doesn't |
| Fail on every version | The compiler rejects it each time |
| Could not be judged | The newest release has no verdict, or the project could not be checked |
| Pass (partial coverage) | All known checks passed, including the newest. Some older checks have no verdict. |
| Fail (partial coverage) | All known checks failed, including the newest. Some older checks have no verdict. |

The report lists the versions with no verdict for each partial result. These rows appear only when needed. A pass followed by a failure still counts as a break if a check in between timed out.

A break is not a fault in the project, and not always a compiler bug. Blood is pre-alpha and changes on purpose, and many breaks are the new release catching something it should.

## Limits

- It only type-checks. A project can pass and still behave differently.
- It checks the latest commit of each project's default branch, and ignores the compiler version that project pins.
- If a lock file is tied to another release, it runs `blood pkg update` first, so dependencies can be newer than the author's.
- A project that vendors part of Blood can break in the vendored copy and not in its own code.
- It checks one folder per repository: the one nearest the top with a `workspace.blood` or `package.blood`.

## Safety

The projects are other people's code. The tool never builds, runs or tests them, and gives each command an environment without your tokens and with a separate home folder. That is not a sandbox: for a list you don't trust, use a container or CI.

## Contributing

Pull requests are welcome, from anyone. Run `python3 -m unittest` first. To add a project to the report, add it to [awesome-blood](https://github.com/neiii/awesome-blood).

## AI use

Much of this code was written with an AI agent.

## License

[MIT](LICENSE)
