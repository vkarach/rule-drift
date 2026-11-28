// Patch B: the dispatch rule is repeated in each entry point.

const checks = {
    portal: o => o.ready && !o.hold,
    api: (o) => o.ready && !o.hold,
    batch: o => { return o.ready && !o.hold; },
};
