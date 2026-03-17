
document.addEventListener('DOMContentLoaded', function() {
    // Detect all forms that might need formulas
    const forms = document.querySelectorAll('form');
    forms.forEach(form => {
        // Monitoring Form (LBP1)
        if (form.querySelector('[name="ppa_allotted_budget"]') && form.querySelector('[name="actual_obligation"]')) {
            setupMonitoringFormulas(form);
        }
        // Expenditure Form (LBP2)
        if (form.querySelector('[name="allotted_budget"]') && form.querySelector('[name="earnmarked"]')) {
            setupExpenditureFormulas(form);
        }
        // AIP Program Form (LBP4)
        if (form.querySelector('[name="ps_budget"]') && form.querySelector('[name="mooe_budget"]')) {
            setupAipFormulas(form);
        }
    });
});

/**
 * Helper to parse formatted or raw numeric values safely
 */
function parseNum(val) {
    if (!val) return 0;
    return parseFloat(val.toString().replace(/,/g, '')) || 0;
}

/**
 * LBP1 - Monitoring Formulas
 */
function setupMonitoringFormulas(form) {
    const allottedInput = form.querySelector('[name="ppa_allotted_budget"]');
    const obligationInput = form.querySelector('[name="actual_obligation"]');
    const remainingInput = form.querySelector('[name="actual_remaining_budget"]');

    if (!allottedInput || !obligationInput || !remainingInput) return;

    function calculate() {
        const allotted = parseNum(allottedInput.value);
        const obligation = parseNum(obligationInput.value);
        remainingInput.value = (allotted - obligation).toFixed(2);
    }

    allottedInput.addEventListener('input', calculate);
    obligationInput.addEventListener('input', calculate);
}

/**
 * LBP2 - Expenditure Formulas
 */
function setupExpenditureFormulas(form) {
    const allottedInput = form.querySelector('[name="allotted_budget"]');
    const earnmarkedInput = form.querySelector('[name="earnmarked"]');
    const obligatedInput = form.querySelector('[name="actual_obligated"]');
    
    const expensesOutput = form.querySelector('[name="expenses_total"]');
    const balanceOutput = form.querySelector('[name="balance_budget"]');

    function calculate() {
        const allotted = parseNum(allottedInput.value);
        const earnmarked = parseNum(earnmarkedInput.value);
        const obligated = parseNum(obligatedInput.value);
        
        const expenses = earnmarked + obligated;
        const balance = allotted - expenses;
        
        if (expensesOutput) expensesOutput.value = expenses.toFixed(2);
        if (balanceOutput) balanceOutput.value = balance.toFixed(2);
    }

    [allottedInput, earnmarkedInput, obligatedInput].forEach(el => {
        if (el) el.addEventListener('input', calculate);
    });
}

/**
 * LBP4 - AIP Program Formulas
 */
function setupAipFormulas(form) {
    const ps = form.querySelector('[name="ps_budget"]');
    const mooe = form.querySelector('[name="mooe_budget"]');
    const co = form.querySelector('[name="co_budget"]');
    const earnmarked = form.querySelector('[name="earnmarked"]');
    const obligated = form.querySelector('[name="obligated"]');
    
    const totalOut = form.querySelector('[name="total_budget"]');
    const expOut = form.querySelector('[name="expenses"]');
    const balOut = form.querySelector('[name="balance"]');
    const utilOut = form.querySelector('[name="utilization_pct"]');

    function calculate() {
        const vPs = parseNum(ps.value);
        const vMooe = parseNum(mooe.value);
        const vCo = parseNum(co.value);
        const vEarn = parseNum(earnmarked.value);
        const vObl = parseNum(obligated.value);
        
        const total = vPs + vMooe + vCo;
        const expenses = vEarn + vObl;
        const balance = total - expenses;
        const utilization = total > 0 ? (expenses / total) * 100 : 0;
        
        if (totalOut) totalOut.value = total.toFixed(2);
        if (expOut) expOut.value = expenses.toFixed(2);
        if (balOut) balOut.value = balance.toFixed(2);
        if (utilOut) utilOut.value = utilization.toFixed(2) + '%';
    }

    [ps, mooe, co, earnmarked, obligated].forEach(el => {
        if (el) el.addEventListener('input', calculate);
    });
}
