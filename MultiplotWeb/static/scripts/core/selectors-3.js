const selectorRegistry = loadUserModules('selectors');

export async function attachPlotSelector(plotDiv, plotType, addArgs) {
    // remove any existing custom selectors
    plotDiv.parent().find('.multiplot-customSelector').remove();

    // add any custom components needed.
    // Custom component function is either a function with the same
    // name as the plot/python function for single-label/selector situations,
    // or a class for category, with static functions for each label
    const custFunc = await getFunc(selectorRegistry, plotType);

    // if neither are found, do nothing. Otherwise, run the code and add the HTML block
    if (!custFunc) {
        return;
    }

    const content = await custFunc.call(plotDiv, addArgs);

    if (content) {
        const selector = $('<div class="multiplot-customSelector">');
        selector.append(content);
        $(plotDiv).parent().find('.multiplot-selectRight').prepend(selector);

        content.onAttached?.();
    }
}

export function closeTypeSelector(button){
    $(button).closest('.multiplot-typeSelector').hide();
    const select=$(button).closest('.multiplot-typeSelectWrapper').find('.multiplot-plotSelect');
    genPlot.call(select.get(0));
}

export function showTypeSelector(){
    $(this).closest('div').find('.multiplot-typeSelector').show();
}

export function generate_type_selector(types, selectedArgs, header, label){
    if(typeof(label)=='undefined'){
        label="Select Types..."
    }

    if(typeof(selectedArgs)!='undefined'){
        selectedArgs=new URLSearchParams(selectedArgs).getAll('types');
    }
    else{
        selectedArgs=[];
    }

    const selButton=$('<button>');
    selButton.text(label);
    selButton.click(showTypeSelector);

    let selectorHTML=`
        <div class="multiplot-typeSelector" style="display:none">
            <div class="multiplot-typeSelectorGuard"></div>
            <div class="multiplot-typeHeader">${header}</div>
            <form class="multiplot-addArgs">
                <div class="multiplot-selectorTypes">
    `

    for(let item of types){
        let item_label, item_value;
        if (Array.isArray(item) && item.length==2){
            [item_label, item_value] = item;
        } else if (typeof item === 'string'){
            item_label=item;
            //strip any HTML tags
            item_value=$('<div>').html(item_label).text();
            //remove spaces
            item_value=item_value.replace(' ','')
        } else {
            console.error('The items must be either a string for an array with exactly two elements.')
        }

        const checked= (selectedArgs.length==0 || selectedArgs.includes(item_value)) ? 'checked' : ''

        selectorHTML+=`
            <input type="checkbox" id="${item_value}Type" name="types" ${checked} value="${item_value}">
            <label for="${item_value}Type">${item_label}</label>
        `
    }

    selectorHTML+=`
                </div>
            </form>
            <div class="multiplot-typesFooter">
                <button type="button" class="multiplot-close" onclick="closeTypeSelector(this)">Close</button>
            </div>
        </div>
    `
    const wrapper=$('<div class="multiplot-typeSelectorWrapper">');
    wrapper.append(selButton);
    wrapper.append(selectorHTML);
    return wrapper;
}

export function generateSubFeatureSelect(selectedFeature){
    const childrenArray = $('#multiplot-volcano option:selected').data('children');
    if(!childrenArray || childrenArray.length===0){
        return //undefined
    }

    const $featureWrapper=$('<div>',{
        class:"hotlink-sub-feature",
        style:"grid-column:1/-1;padding-top:10px;"
    });

    $featureWrapper.append('<label>Sub Feature:</label>')
    const $featureSelect=$('<select>',{
        class:"hotlink-sub-select",
        name:"subFeature",
        style:"margin-left:5px;"
    });

    //none option: use the main feature
    const $noneOption = $('<option>', {
        value: '__NONE__',
        text: 'None',
        selected: 'selected'
    });

    $featureSelect.append($noneOption);

    selectedFeature=selectedFeature ?? 'ak171' //Korovin by default, though this only applies to Atka...
    childrenArray.forEach(child => {
        const $option = $('<option>', {
            value: child.id,
            text: child.name
        });

        if(selectedFeature==child.id){
            $option.attr('selected',true);
        }

        $featureSelect.append($option);
    });

    $featureWrapper.append($featureSelect);

    return $featureWrapper
}
