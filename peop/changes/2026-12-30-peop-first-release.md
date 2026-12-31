# Minor

#### Added

- **peop answers who the current person is, from sources a caller lists in order.** It comes with three: `config`, a name the caller's config gives; `system`, the login name; and `given`, an identity another program gave, such as a Relay login, which peop keeps in a file so it is known while that program is closed. Each answers with an `Identity`, a person's or a lemon's, whose key (`<source>:<id>`), when it has one, is what decides who somebody is ([README](https://github.com/calebgregory/marj/tree/main/peop#readme)).
- **peop keeps which lemons are the current person's own** (`peop.my_lemons`): the ones that have signed something on this machine.
