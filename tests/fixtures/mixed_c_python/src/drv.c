/**
 * @file drv.c
 * @brief Driver used as a mixed C + Python fixture.
 */

static int helper(int x)
{
    return x + 1;
}

/** @brief Start the driver. */
int init(int value)
{
    if (value > 3) {
        return helper(value);
    }
    return 0;
}
